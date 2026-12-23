"""Read-only LoL Blue vs. Red Side Winrate Statistics (SGP + LCU API).

Zero external dependencies (Python 3 standard library only).
Uses League Client's local entitlements token + SGP match-history endpoint to paginate
hundreds/thousands of historical matches (bypassing Tencent LCU's 20-game cap),
with automatic fallback to LCU match history.
"""
import argparse
import base64
from collections import defaultdict
import ctypes
import json
from pathlib import Path
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request

MODE_LABELS = {
    "KIWI": "海克斯大乱斗",
    "ARAM": "极地大乱斗",
    "CLASSIC": "召唤师峡谷",
    "CHERRY": "斗魂竞技场",
    "URF": "无限火力",
    "ULTBOOK": "终极魔典",
}

SGP_MATCH_HISTORY_URLS = {
    # Tencent CN servers
    "TENCENT_HN1": "https://hn1-k8s-sgp.lol.qq.com:21019",
    "TENCENT_HN10": "https://hn10-k8s-sgp.lol.qq.com:21019",
    "TENCENT_TJ100": "https://tj100-sgp.lol.qq.com:21019",
    "TENCENT_TJ101": "https://tj101-sgp.lol.qq.com:21019",
    "TENCENT_NJ100": "https://nj100-sgp.lol.qq.com:21019",
    "TENCENT_GZ100": "https://gz100-sgp.lol.qq.com:21019",
    "TENCENT_CQ100": "https://cq100-sgp.lol.qq.com:21019",
    "TENCENT_BGP2": "https://bgp2-k8s-sgp.lol.qq.com:21019",
    "TENCENT_PBE": "https://pbe-sgp.lol.qq.com:21019",
    "TENCENT_PREPBE": "https://prepbe-sgp.lol.qq.com:21019",
    # Global Riot servers
    "TW2": "https://apse1-red.pp.sgp.pvp.net",
    "SG2": "https://apse1-red.pp.sgp.pvp.net",
    "VN2": "https://apse1-red.pp.sgp.pvp.net",
    "OC1": "https://apse1-red.pp.sgp.pvp.net",
    "KR": "https://apne1-red.pp.sgp.pvp.net",
    "JP": "https://apne1-red.pp.sgp.pvp.net",
    "JP1": "https://apne1-red.pp.sgp.pvp.net",
    "NA1": "https://usw2-red.pp.sgp.pvp.net",
    "BR1": "https://usw2-red.pp.sgp.pvp.net",
    "LA1": "https://usw2-red.pp.sgp.pvp.net",
    "LA2": "https://usw2-red.pp.sgp.pvp.net",
    "PBE": "https://usw2-red.pp.sgp.pvp.net",
    "EUW": "https://euc1-red.pp.sgp.pvp.net",
    "EUW1": "https://euc1-red.pp.sgp.pvp.net",
    "EUN1": "https://euc1-red.pp.sgp.pvp.net",
    "RU": "https://euc1-red.pp.sgp.pvp.net",
    "TR1": "https://euc1-red.pp.sgp.pvp.net",
}

CHAMPION_NAMES_FALLBACK = {
    2: "奥拉夫", 4: "卡牌", 15: "希维尔", 17: "提莫", 20: "努努",
    22: "艾希", 30: "死歌", 31: "大虫子", 37: "琴女", 54: "石头人",
    57: "大树", 63: "火男", 67: "薇恩", 75: "狗头", 79: "酒桶",
    86: "盖伦", 126: "杰斯", 166: "阿克尚", 236: "卢锡安", 901: "小火龙",
}


def is_admin() -> bool:
    if sys.platform != "win32":
        return True
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _run_hidden(cmd: list[str], timeout: float = 5.0) -> str:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        out = subprocess.check_output(
            cmd,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            timeout=timeout,
        )
        return out.decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _parse_cmdline(text: str) -> dict | None:
    if not text:
        return None
    port_m = re.search(r"--app-port=(\d+)", text)
    token_m = re.search(r"--remoting-auth-token=([\w-]+)", text)
    if not port_m or not token_m:
        return None
    region_m = re.search(r"--region=([\w-]+)", text)
    rso_m = re.search(r"--rso_platform_id=([\w-]+)", text)
    return {
        "port": port_m.group(1),
        "token": token_m.group(1),
        "region": (region_m.group(1) if region_m else "").upper(),
        "rso_platform_id": (rso_m.group(1) if rso_m else "").upper(),
    }


def _read_lockfile() -> dict | None:
    candidates: list[Path] = []
    if sys.platform == "win32":
        try:
            import winreg

            for root, sub in (
                (winreg.HKEY_CURRENT_USER, r"Software\Tencent\LOL"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Tencent\LOL"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Tencent\LOL"),
            ):
                try:
                    with winreg.OpenKey(root, sub) as k:
                        inst, _ = winreg.QueryValueEx(k, "InstallPath")
                        if inst:
                            candidates.append(Path(inst) / "LeagueClient" / "lockfile")
                except OSError:
                    pass
        except Exception:
            pass
        for drive in ("C", "D", "E", "F", "G"):
            candidates.append(Path(f"{drive}:\\Riot Games\\League of Legends\\lockfile"))
    for p in candidates:
        try:
            if p.exists() and p.stat().st_size > 0:
                parts = p.read_text(encoding="utf-8", errors="ignore").strip().split(":")
                if len(parts) >= 4 and parts[2].isdigit() and parts[3]:
                    return {"port": parts[2], "token": parts[3], "region": "", "rso_platform_id": ""}
        except OSError:
            pass
    return None


def discover_lcu() -> dict | None:
    out = _run_hidden(
        [
            "powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command",
            "(Get-CimInstance Win32_Process -Filter \"Name='LeagueClientUx.exe'\").CommandLine",
        ],
        timeout=5.0,
    )
    cred = _parse_cmdline(out)
    if cred:
        return cred
    return _read_lockfile()


class LCUClient:
    def __init__(self, port: str, token: str) -> None:
        self.port = port
        self.token = token
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=ctx),
        )
        self._auth = base64.b64encode(f"riot:{token}".encode("utf-8")).decode("ascii")

    def get_json(self, path: str) -> tuple[int, object]:
        url = f"https://127.0.0.1:{self.port}{path}"
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"Basic {self._auth}", "Accept": "application/json"},
            method="GET",
        )
        try:
            with self._opener.open(req, timeout=8.0) as resp:
                raw = resp.read().decode("utf-8", errors="ignore")
                return resp.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            return e.code, None
        except Exception:
            return 0, None


class SGPClient:
    def __init__(self, base_url: str, access_token: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.access_token = access_token
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        # Bypass system proxy so Tencent direct SGP endpoints work reliably even with VPN/proxies
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=ctx),
        )

    def get_json(self, path: str) -> tuple[int, object]:
        url = f"{self.base_url}{path}"
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {self.access_token}",
                "Accept": "application/json",
                "User-Agent": "LeagueOfLegendsClient",
            },
            method="GET",
        )
        try:
            with self._opener.open(req, timeout=12.0) as resp:
                raw = resp.read().decode("utf-8", errors="ignore")
                return resp.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            return e.code, None
        except Exception:
            return 0, None


def resolve_sgp_server_id(client: LCUClient, region: str, rso_platform_id: str) -> str:
    reg = (region or "").upper()
    plat = (rso_platform_id or "").upper()

    if not reg or not plat:
        code, rl = client.get_json("/riotclient/region-locale")
        if code == 200 and isinstance(rl, dict) and not reg:
            reg = str(rl.get("region") or "").upper()
        code2, sess = client.get_json("/lol-rso-auth/v1/authorization")
        if code2 == 200 and isinstance(sess, dict) and not plat:
            plat = str(sess.get("currentPlatformId") or "").upper()
        if not plat:
            code3, login = client.get_json("/lol-login/v1/session")
            if code3 == 200 and isinstance(login, dict):
                plat = str(login.get("platformId") or "").upper()

    if reg == "TENCENT" and plat:
        return f"TENCENT_{plat}"
    if plat and f"TENCENT_{plat}" in SGP_MATCH_HISTORY_URLS:
        return f"TENCENT_{plat}"
    if plat in SGP_MATCH_HISTORY_URLS:
        return plat
    if reg in SGP_MATCH_HISTORY_URLS:
        return reg
    return f"{reg}_{plat}".strip("_")


def fetch_champion_names(client: LCUClient) -> dict[int, str]:
    names = dict(CHAMPION_NAMES_FALLBACK)
    code, data = client.get_json("/lol-game-data/assets/v1/champion-summary.json")
    if code == 200 and isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                cid = item.get("id")
                name = item.get("name")
                if isinstance(cid, int) and cid > 0 and isinstance(name, str) and name:
                    names[cid] = name
    return names


def fetch_sgp_matches(
    lcu: LCUClient,
    puuid: str,
    sgp_server_id: str,
    max_games: int = 2000,
) -> tuple[list[dict], str]:
    """Fetch full match history via SGP SUMMARY API (100 games/page). Returns (games, source_note)."""
    base_url = SGP_MATCH_HISTORY_URLS.get(sgp_server_id)
    if not base_url:
        return [], f"未匹配到 SGP 服务器地址 ({sgp_server_id})"

    code, ent = lcu.get_json("/entitlements/v1/token")
    access_token = ent.get("accessToken") if code == 200 and isinstance(ent, dict) else None
    if not access_token:
        return [], f"无法获取客户端 entitlements 令牌 (HTTP {code})"

    sgp = SGPClient(base_url, access_token)
    seen_ids: set[int] = set()
    collected: list[dict] = []
    page_size = 100

    for start in range(0, max_games, page_size):
        count = min(page_size, max_games - start)
        sc, data = sgp.get_json(
            f"/match-history-query/v1/products/lol/player/{puuid}/SUMMARY?startIndex={start}&count={count}"
        )
        if sc != 200 or not isinstance(data, dict):
            if not collected:
                return [], f"SGP 接口返回 HTTP {sc} ({sgp_server_id})"
            break
        games = data.get("games")
        if not isinstance(games, list) or not games:
            break

        new_in_page = 0
        for item in games:
            if not isinstance(item, dict):
                continue
            g = item.get("json") if isinstance(item.get("json"), dict) else item
            gid = g.get("gameId")
            if gid in seen_ids:
                continue
            if gid is not None:
                seen_ids.add(gid)
            collected.append(g)
            new_in_page += 1

        print(f"\r  [SGP {sgp_server_id}] 已读取 {len(collected)} 场对局...", end="", flush=True)
        if new_in_page == 0 or len(games) < count:
            break
        time.sleep(0.12)

    print("\r" + " " * 48 + "\r", end="", flush=True)
    return collected, f"SGP ({sgp_server_id})"


def fetch_lcu_matches_fallback(client: LCUClient, puuid: str | None) -> list[dict]:
    path = (
        f"/lol-match-history/v1/products/lol/{puuid}/matches?begIndex=0&endIndex=19"
        if puuid
        else "/lol-match-history/v1/products/lol/current-summoner/matches"
    )
    code, data = client.get_json(path)
    if code == 200 and isinstance(data, dict):
        games_obj = data.get("games")
        games = games_obj.get("games", []) if isinstance(games_obj, dict) else []
        return games if isinstance(games, list) else []
    return []


def _find_self_participant(game: dict, puuid: str | None) -> dict | None:
    participants = game.get("participants")
    if not isinstance(participants, list) or not participants:
        return None
    if len(participants) == 1:
        return participants[0] if isinstance(participants[0], dict) else None
    if puuid:
        # SGP format: puuid directly on participant
        for p in participants:
            if isinstance(p, dict) and p.get("puuid") == puuid:
                return p
        # LCU format: participantIdentities maps participantId -> player.puuid
        identities = game.get("participantIdentities")
        if isinstance(identities, list):
            for ident in identities:
                if not isinstance(ident, dict):
                    continue
                player = ident.get("player")
                if isinstance(player, dict) and player.get("puuid") == puuid:
                    pid = ident.get("participantId")
                    for p in participants:
                        if isinstance(p, dict) and p.get("participantId") == pid:
                            return p
    return participants[0] if isinstance(participants[0], dict) else None


def parse_match_records(
    games: list[dict],
    puuid: str | None = None,
    skip_remake_sec: int = 240,
) -> tuple[list[dict], int]:
    """Parse both SGP (flat participant stats) and LCU (nested participant.stats) game records."""
    records: list[dict] = []
    remakes = 0

    for g in games:
        dur = int(g.get("gameDuration") or 0)
        if dur < skip_remake_sec:
            remakes += 1
            continue
        p = _find_self_participant(g, puuid)
        if not p:
            continue
        team_id = p.get("teamId")
        if team_id == 100:
            side = "blue"
        elif team_id == 200:
            side = "red"
        else:
            continue

        # Support both SGP flat fields and LCU nested 'stats' dict
        stats = p.get("stats") if isinstance(p.get("stats"), dict) else p
        if stats.get("gameEndedInEarlySurrender"):
            remakes += 1
            continue

        records.append({
            "mode": str(g.get("gameMode") or "UNKNOWN"),
            "side": side,
            "win": bool(stats.get("win")),
            "k": int(stats.get("kills") or 0),
            "d": int(stats.get("deaths") or 0),
            "a": int(stats.get("assists") or 0),
            "champ_id": int(p.get("championId") or 0),
            "ts": int(g.get("gameCreation") or 0),
        })
    return records, remakes


def _fmt_bucket(recs: list[dict]) -> str:
    n = len(recs)
    if n == 0:
        return "   0 场    --   (KDA --)"
    wins = sum(1 for r in recs if r["win"])
    wr = wins * 100.0 / n
    k = sum(r["k"] for r in recs)
    d = sum(r["d"] for r in recs)
    a = sum(r["a"] for r in recs)
    kda = (k + a) / max(1, d)
    return f"{n:4d} 场  {wins:3d} 胜  {wr:5.1f}%  (KDA {kda:.2f})"


def _print_comparison(title: str, recs: list[dict]) -> None:
    blue = [r for r in recs if r["side"] == "blue"]
    red = [r for r in recs if r["side"] == "red"]
    print(f"【{title}】共 {len(recs)} 场（蓝 {len(blue)} / 红 {len(red)}）")
    print(f"  蓝色方 (左下): {_fmt_bucket(blue)}")
    print(f"  红色方 (右上): {_fmt_bucket(red)}")
    if blue and red:
        b_wr = sum(1 for r in blue if r["win"]) * 100.0 / len(blue)
        r_wr = sum(1 for r in red if r["win"]) * 100.0 / len(red)
        diff = b_wr - r_wr
        sign = "+" if diff >= 0 else ""
        print(f"  蓝红胜率差   : {sign}{diff:.1f}%（{'蓝方更顺' if diff > 0 else ('红方更顺' if diff < 0 else '持平')}）")
    print()


def print_report(
    summoner_name: str,
    records: list[dict],
    remakes: int,
    champ_names: dict[int, str],
    source_note: str,
) -> None:
    import datetime

    print("=" * 60)
    print(f"  英雄联盟 红蓝方胜率统计  |  召唤师: {summoner_name}")
    print("=" * 60)
    ts_list = [r["ts"] for r in records if r.get("ts")]
    date_span = ""
    if ts_list:
        d0 = datetime.datetime.fromtimestamp(min(ts_list) / 1000).strftime("%Y-%m-%d")
        d1 = datetime.datetime.fromtimestamp(max(ts_list) / 1000).strftime("%Y-%m-%d")
        date_span = f"  时间跨度: {d0} ~ {d1}\n"

    print(f"  数据通道: {source_note}")
    if date_span:
        print(date_span, end="")
    print(f"  有效对局: {len(records)} 场（已过滤 {remakes} 场重开/超短局）\n")

    if not records:
        print("  暂未读取到近期有效战绩。")
        return

    _print_comparison("全部模式总计", records)

    by_mode: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        by_mode[r["mode"]].append(r)

    if len(by_mode) > 1:
        for mode, m_recs in sorted(by_mode.items(), key=lambda kv: -len(kv[1])):
            label = MODE_LABELS.get(mode, mode)
            _print_comparison(f"{label} ({mode})", m_recs)

    by_champ: dict[int, list[dict]] = defaultdict(list)
    for r in records:
        if r["champ_id"]:
            by_champ[r["champ_id"]].append(r)

    top_champs = sorted(
        [(cid, crecs) for cid, crecs in by_champ.items() if len(crecs) >= 3],
        key=lambda kv: (-len(kv[1]), kv[0]),
    )[:15]

    if top_champs:
        print("【常用英雄红蓝方对比（≥3 场）】")
        for cid, crecs in top_champs:
            cname = champ_names.get(cid, f"#{cid}")
            b = [r for r in crecs if r["side"] == "blue"]
            rd = [r for r in crecs if r["side"] == "red"]
            b_txt = f"{sum(r['win'] for r in b)}/{len(b)} ({sum(r['win'] for r in b)*100/len(b):.0f}%)" if b else "-"
            r_txt = f"{sum(r['win'] for r in rd)}/{len(rd)} ({sum(r['win'] for r in rd)*100/len(rd):.0f}%)" if rd else "-"
            print(f"  {cname:<10} 共{len(crecs):3d}场 | 蓝: {b_txt:<13} | 红: {r_txt}")
        print()


def main() -> int:
    parser = argparse.ArgumentParser(description="LoL Blue vs Red Side Winrate Stats (SGP + LCU)")
    parser.add_argument("--max", type=int, default=2000, help="Max historical matches to fetch (default: 2000)")
    args = parser.parse_args()

    cred = discover_lcu()
    if not cred:
        print("未连接到英雄联盟客户端。")
        if not is_admin():
            print("提示：国服客户端为管理员权限运行，请双击 统计红蓝方胜率.bat（自动提权）。")
        else:
            print("请确认英雄联盟客户端已启动并登录大厅。")
        return 1

    lcu = LCUClient(cred["port"], cred["token"])
    code, me = lcu.get_json("/lol-summoner/v1/current-summoner")
    if code != 200 or not isinstance(me, dict):
        print(f"读取当前召唤师信息失败（HTTP {code}），请确认已登录客户端大厅。")
        return 1

    puuid = me.get("puuid")
    summoner_name = me.get("gameName") or me.get("displayName") or "当前召唤师"
    tag = me.get("tagLine")
    if tag:
        summoner_name = f"{summoner_name}#{tag}"

    champ_names = fetch_champion_names(lcu)
    sgp_server_id = resolve_sgp_server_id(lcu, cred.get("region", ""), cred.get("rso_platform_id", ""))

    print(f"正在通过 SGP 全量通道拉取历史战绩（最多 {args.max} 场），请稍候...")
    games, source_note = fetch_sgp_matches(lcu, puuid, sgp_server_id, max_games=args.max) if puuid else ([], "缺少 puuid")
    if not games:
        print(f"  SGP 通道不可用（{source_note}），已回退本地 LCU（最多 20 场）...")
        games = fetch_lcu_matches_fallback(lcu, puuid)
        source_note = "LCU 回退（国服接口上限 20 场）"

    records, remakes = parse_match_records(games, puuid=puuid)
    print_report(summoner_name, records, remakes, champ_names, source_note)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

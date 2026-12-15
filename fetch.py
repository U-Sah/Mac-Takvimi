# -*- coding: utf-8 -*-
"""
Bein Connect / TV+ / Tabii — aylık maç listesi toplayıcı.

Kaynak: sporekrani.com (kanal yayın akışı sayfalarındaki JSON durumu).
Kanalın hangi platformlarda yayınlandığı bilgisi (Digiturk/Web/Turkcell TV+ ...)
aynı sayfadaki "eventChannels" alanından okunur.

Kullanım:
    python fetch.py               # önümüzdeki 45 gün: kanal yayın akışı + futbol takım fikstürleri
    python fetch.py --days 60     # daha uzun ufuk
    python fetch.py --teams-only  # sadece futbol takım kataloğunu yenile
    python fetch.py --quick       # sadece kanal yayın akışı (takım kataloğuna dokunmaz)
    python fetch.py --no-merge    # eski veriyi koruma, sıfırdan yaz

Ağ notu: bu makinede Python'un kendi TLS okuması büyük yanıtlarda kesiliyor
(IncompleteRead / timeout); Windows'un curl.exe'si aynı sayfaları sorunsuz alıyor.
http_get önce curl ile dener, yoksa urllib'e düşer.
"""
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
import http.client
from concurrent.futures import ThreadPoolExecutor
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://www.sporekrani.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
TR = timezone(timedelta(hours=3))

# Kanal slug'ları: sitede yayın akışı olan beIN / tabii / S Sport / TRT kanalları
CHANNELS = [
    "bein-sports-1", "bein-sports-2", "bein-sports-3", "bein-sports-4",
    "bein-sports-5", "bein-sports-6", "bein-sports-7", "bein-sports-8",
    "bein-sports-max-1", "bein-sports-max-2", "bein-sports-max-3",
    "bein-sports-max-4", "bein-sports-max-5",
    "bein-connect",
    "tabii-spor", "tabii-spor-1", "tabii-spor-2", "tabii-spor-3",
    "tabii-spor-4", "tabii-spor-5", "tabii-spor-6",
    # S Sport (TV+ / S Sport Plus / Disney+)
    "s-sport", "s-sport-2",
    # TRT (TRT 1, TRT Spor, TRT Spor Yıldız — TV+ ve şifresiz)
    "trt-1", "trt-spor", "trt-spor-yildiz",
]

# ---------------------------------------------------------------- takım kataloğu
# Sadece FUTBOL takımları. slug: sporekrani.com/home/team/<slug>
# Kaynakta "Galatasaray" adı kadın/A2 maçlarında "Galatasaray" olarak da geçer;
# ana takımı ayırmak için "alias" alanı kullanılır (ada eşit ya da ada başlayıp
# alias'tan farklıysa -> alt takım sayılır).
FOOTBALL_TEAMS = [
    # Trendyol Süper Lig 2026/27
    {"slug": "galatasaray",        "name": "Galatasaray",        "league": "Trendyol Süper Lig"},
    {"slug": "fenerbahce",         "name": "Fenerbahçe",         "league": "Trendyol Süper Lig"},
    {"slug": "besiktas",           "name": "Beşiktaş",           "league": "Trendyol Süper Lig"},
    {"slug": "trabzonspor",        "name": "Trabzonspor",        "league": "Trendyol Süper Lig"},
    {"slug": "istanbul-basaksehir","name": "İstanbul Başakşehir","league": "Trendyol Süper Lig"},
    {"slug": "samsunspor",         "name": "Samsunspor",         "league": "Trendyol Süper Lig"},
    {"slug": "gaziantep-fk",       "name": "Gaziantep FK",       "league": "Trendyol Süper Lig"},
    {"slug": "konyaspor",          "name": "Konyaspor",          "league": "Trendyol Süper Lig"},
    {"slug": "eyupspor",           "name": "Eyüpspor",           "league": "Trendyol Süper Lig"},
    {"slug": "goztepe",            "name": "Göztepe",            "league": "Trendyol Süper Lig"},
    {"slug": "alanyaspor",         "name": "Alanyaspor",         "league": "Trendyol Süper Lig"},
    {"slug": "rizespor",           "name": "Ç.Rizespor",         "league": "Trendyol Süper Lig"},
    {"slug": "kocaelispor",        "name": "Kocaelispor",        "league": "Trendyol Süper Lig"},
    {"slug": "genclerbirligi",     "name": "Gençlerbirliği",     "league": "Trendyol Süper Lig"},
    {"slug": "erzurumspor",        "name": "Erzurumspor",        "league": "Trendyol Süper Lig"},
    {"slug": "corum-fk",           "name": "Çorum FK",           "league": "Trendyol Süper Lig"},
    {"slug": "kasimpasa",          "name": "Kasımpaşa",          "league": "Trendyol Süper Lig"},
    {"slug": "amedspor",           "name": "Amedspor",           "league": "Trendyol Süper Lig"},
    # Trendyol 1. Lig
    {"slug": "bursaspor",          "name": "Bursaspor",          "league": "Trendyol 1. Lig"},
    {"slug": "boluspor",           "name": "Boluspor",           "league": "Trendyol 1. Lig"},
    {"slug": "istanbulspor",       "name": "İstanbulspor",       "league": "Trendyol 1. Lig"},
    {"slug": "umraniyespor",       "name": "Ümraniyespor",       "league": "Trendyol 1. Lig"},
    {"slug": "sariyer",            "name": "Sarıyer",            "league": "Trendyol 1. Lig"},
    {"slug": "bandirmaspor",       "name": "Bandırmaspor",       "league": "Trendyol 1. Lig"},
    {"slug": "kayserispor",        "name": "Kayserispor",        "league": "Trendyol 1. Lig"},
    {"slug": "batman-petrol",      "name": "Batman Petrol",      "league": "Trendyol 1. Lig"},
    # Avrupa
    {"slug": "real-madrid",        "name": "Real Madrid",        "league": "İspanya La Liga"},
    {"slug": "barcelona",          "name": "Barcelona",          "league": "İspanya La Liga"},
    {"slug": "atletico-madrid",    "name": "Atletico Madrid",    "league": "İspanya La Liga"},
    {"slug": "bayern-munih",       "name": "Bayern Münih",       "league": "Almanya Bundesliga"},
    {"slug": "arsenal",            "name": "Arsenal",            "league": "İngiltere Premier Lig"},
    {"slug": "chelsea",            "name": "Chelsea",            "league": "İngiltere Premier Lig"},
    {"slug": "liverpool",          "name": "Liverpool",          "league": "İngiltere Premier Lig"},
    {"slug": "manchester-city",    "name": "Manchester City",    "league": "İngiltere Premier Lig"},
    {"slug": "manchester-utd",     "name": "Manchester Utd",     "league": "İngiltere Premier Lig"},
    {"slug": "inter",              "name": "Inter",              "league": "İtalya Serie A"},
    {"slug": "napoli",             "name": "Napoli",             "league": "İtalya Serie A"},
    {"slug": "psg",                "name": "PSG",                "league": "Fransa Ligue 1"},
    {"slug": "karagumruk",         "name": "Fatih Karagümrük",   "league": "Trendyol 1. Lig"},
    {"slug": "giresunspor",        "name": "Giresunspor",        "league": "Trendyol 1. Lig"},
    {"slug": "bodrumspor",         "name": "Bodrumspor",         "league": "Trendyol 1. Lig"},
    {"slug": "igdir-fk",           "name": "Iğdır FK",           "league": "Trendyol 1. Lig"},
]

# Ana takım filtresi: kadın / U19 / A2 / rezerv maçlarını ayıklar
SUB_TEAM_WORDS = ("kadin", "u19", "u21", "u17", "a2", "rezerv", "paf")
SUB_LEAGUE_WORDS = ("kadin", "kadın", "u19", "u21", "u17", "a2", "rezerv", "paf",
                    "espor", "e-spor", "fifa")

# TRT 1 gibi kanallar bazı maçları yalnız "şifresiz" olarak yayınlar; platform
# eşleşmesi kanal adından da okunur.
CHANNEL_TAGS = [
    (("trt 1", "trt1", "trt spor", "trt spor yildiz"), "trt"),
    (("s sport",), "ssport"),
    (("tabii",), "tabii"),
]

# "Futbol Programi", "Spor Programi" gibi maç olmayan yayınlar
CHANNEL_WORKERS = 6
TEAM_WORKERS = 6

PROGRAM_LEAGUES = {"Futbol Programi", "Spor Programi", "Programlar",
                   "Günün Yarişlari", "Günün Yarışları"}


_CURL = None


def _curl_exe():
    """Windows 10+ ile gelen curl.exe (System32). Yoksa None."""
    global _CURL
    if _CURL is None:
        sysroot = os.environ.get("SystemRoot", r"C:\Windows")
        cands = [os.path.join(sysroot, "System32", "curl.exe"),
                 shutil.which("curl") or "", "curl"]
        _CURL = ""
        for c in cands:
            if not c:
                continue
            try:
                p = subprocess.run([c, "--version"], capture_output=True, timeout=10)
                if p.returncode == 0 and b"curl" in p.stdout:
                    _CURL = c
                    break
            except Exception:
                continue
    return _CURL or None


def _http_urllib(url, tries):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA,
                                                       "Accept-Language": "tr-TR,tr;q=0.9"})
            ctx = ssl.create_default_context()
            with urllib.request.urlopen(req, timeout=20, context=ctx) as r:
                chunks = []
                try:
                    while True:
                        b = r.read(65536)
                        if not b:
                            break
                        chunks.append(b)
                except http.client.IncompleteRead as e:
                    chunks.append(e.partial or b"")
                raw = b"".join(chunks)
                if raw:
                    return raw.decode("utf-8", "ignore")
                raise OSError("boş yanıt")
        except Exception as e:
            last = e
            time.sleep(1.5 * (i + 1))
    raise last


def data_path():
    """veri.json'un yeri: EXE'de EXE'nin yanı; betikte betiğin yanı.
    MAC_DATA_DIR ortam değişkeniyle başka klasöre alınabilir."""
    env = os.environ.get("MAC_DATA_DIR")
    if env:
        os.makedirs(env, exist_ok=True)
        return os.path.join(env, "veri.json")
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "veri.json")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "veri.json")


def http_get(url, tries=3):
    """Sayfayı indir. Önce Windows curl.exe (bu ağda Python TLS'i kesiliyor),
    o yoksa/başarısızsa urllib. Yanıt tam değilse yeniden dener."""
    exe = _curl_exe()
    last = None
    if exe:
        for i in range(tries):
            try:
                p = subprocess.run(
                    [exe, "-sS", "--fail", "--compressed", "--http1.1",
                     "-m", "40", "--connect-timeout", "10",
                     "-A", UA, "-H", "Accept-Language: tr-TR,tr;q=0.9", url],
                    capture_output=True, timeout=50)
                if p.returncode == 0 and len(p.stdout) > 500:
                    return p.stdout.decode("utf-8", "ignore")
                last = RuntimeError("curl exit %d: %s" % (
                    p.returncode, p.stderr.decode(errors="replace").strip()[:100]))
            except Exception as e:
                last = e
            time.sleep(1.0 * (i + 1))
        if os.environ.get("MAC_HTTP_FORCE_URLLIB"):
            raise last
    return _http_urllib(url, tries if not exe else 1)


def parse_state(html):
    m = re.search(r"window\.__INITIAL_STATE__=(.*?);?</script>", html, re.S)
    if not m:
        return None
    return json.JSONDecoder().raw_decode(m.group(1))[0]


def classify(platforms, channel_name=""):
    """Platform listesinden abonelik etiketleri üret.

    tv+   : Turkcell TV+ listesinde
    bein  : Digiturk/Web (beIN Connect üzerinden)
    ssport: S Sport / S Sport Plus / S Sport 2 (S Sport Plus aboneliği)
    trt   : TRT kanalları (TRT 1, TRT Spor, TRT Spor Yıldız)
    """
    tags = []
    low = [p.lower() for p in platforms]
    if any("turkcell" in p for p in low):
        tags.append("tv+")
    if any(p in ("web", "digiturk") for p in low):
        tags.append("bein")
    if any("s sport" in p or "disney" in p for p in low) or \
            channel_name.lower().startswith("s sport"):
        tags.append("ssport")
    if channel_name.upper().startswith("TRT"):
        tags.append("trt")
    cn = channel_name.lower()
    for needles, tag in CHANNEL_TAGS:
        if tag not in tags and any(n in cn for n in needles):
            tags.append(tag)
    return tags


def fetch_channel(slug):
    html = http_get(f"{BASE}/home/channel/{slug}")
    state = parse_state(html)
    if not state:
        return [], {}
    common = state.get("common", {})
    meta = {}
    for cid, c in (common.get("eventChannels") or {}).items():
        platforms = [p.get("name", "") for p in (c.get("providers") or [])]
        meta[int(cid)] = {
            "name": c.get("name") or slug,
            "platforms": platforms,
            "tags": classify(platforms, c.get("name") or ""),
        }
    rows = []
    for r in common.get("eventRows") or []:
        for cid in r.get("channels") or []:
            cm = meta.get(int(cid), {"name": slug, "platforms": [], "tags": []})
            rows.append({
                "eventId": r.get("id"),
                "id": f"{r.get('id')}-{cid}",
                "dt": r.get("date_time"),
                "name": (r.get("name") or "").strip(),
                "league": (r.get("league_name") or "").strip(),
                "sport": (r.get("sport_name") or "").strip(),
                "channel": cm["name"],
                "channelId": cid,
                "platforms": cm["platforms"],
                "tags": cm["tags"],
                "stadium": r.get("stadium") or "",
                "city": r.get("city") or "",
                "url": BASE + (r.get("se_slug") or ""),
            })
    return rows, meta


def norm(s):
    return (s or "").lower().replace("ı", "i").replace("İ", "i")


def fetch_team(team):
    """Takımın futbol fikstürünü çeker; kadın/U19/rezerv maçlarını ayıklar."""
    slug = team["slug"]
    html = http_get(f"{BASE}/home/team/{slug}")
    state = parse_state(html)
    if not state:
        return [], None, []
    common = state.get("common", {})
    meta = {}
    for cid, c in (common.get("eventChannels") or {}).items():
        platforms = [p.get("name", "") for p in (c.get("providers") or [])]
        meta[int(cid)] = {
            "name": c.get("name") or "",
            "platforms": platforms,
            "tags": classify(platforms, c.get("name") or ""),
        }
    logo, leagues, rows, skipped = "", set(), [], 0
    base = norm(team["name"])
    for r in common.get("eventRows") or []:
        if r.get("sport_name") != "Futbol":
            continue
        home, away = r.get("home_name") or "", r.get("away_name") or ""
        # bu takımın ana futbol takımı bu maçta oynuyor mu?
        if any(w in norm(r.get("league_name")) for w in SUB_LEAGUE_WORDS):
            skipped += 1
            continue
        side = None
        for nm in (home, away):
            n = norm(nm)
            if n == base or (n.startswith(base) and not any(w in n for w in SUB_TEAM_WORDS)):
                side = nm
        if not side:
            skipped += 1
            continue
        leagues.add(r.get("league_name") or "")
        for cid in r.get("channels") or []:
            cm = meta.get(int(cid), {"name": "", "platforms": [], "tags": []})
            rows.append({
                "eventId": r.get("id"),
                "id": f"t{slug}-{r.get('id')}-{cid}",
                "dt": r.get("date_time"),
                "name": (r.get("name") or "").strip(),
                "league": (r.get("league_name") or "").strip(),
                "sport": "Futbol",
                "channel": cm["name"],
                "channelId": cid,
                "platforms": cm["platforms"],
                "tags": cm["tags"],
                "stadium": r.get("stadium") or "",
                "city": r.get("city") or "",
                "url": BASE + (r.get("se_slug") or ""),
                "team": team["name"],
                "home": side == home,
            })
    # logo: ana futbol takımının geçtiği maç satırlarındaki ikondan
    for r in common.get("eventRows") or []:
        if r.get("sport_name") != "Futbol":
            continue
        if norm(r.get("home_name")) == base:
            logo = r.get("home_icon") or ""
            break
        if norm(r.get("away_name")) == base:
            logo = r.get("away_icon") or ""
            break
    if not logo:
        for t in (common.get("data", {}).get("featuredTeams") or []):
            if norm(t.get("name")) == base:
                logo = t.get("icon") or ""
                break
    return rows, {"logo": logo, "leagues": sorted(leagues)}, skipped


def upcoming_notifications(data, minutes=60, now=None):
    """Başlamasına `minutes` kalan yayınları, aynı maçın kanallarını birleştirerek döndürür."""
    now = now or datetime.now(TR)
    groups = {}
    for e in data.get("events", []):
        when = datetime.fromisoformat(e["iso"])
        delta = (when - now).total_seconds() / 60.0
        if 0 <= delta <= minutes:
            key = f"{e.get('eventId')}|{e['iso']}"
            g = groups.setdefault(key, {
                "name": e["name"], "league": e["league"], "sport": e.get("sport", ""),
                "iso": e["iso"], "minutes": round(delta), "channels": [], "tags": set(),
            })
            if e["channel"] and e["channel"] not in g["channels"]:
                g["channels"].append(e["channel"])
            g["tags"].update(e.get("tags") or [])
    out = []
    for g in groups.values():
        g["tags"] = sorted(g["tags"])
        out.append(g)
    return sorted(out, key=lambda x: x["iso"])


def main(days=None):
    if days is None:
        days = 45
        if "--days" in sys.argv:
            # "--days 45" ve "--days=45" iki bicim de kabul edilir
            arg = sys.argv[sys.argv.index("--days") + 1] if "--days" in sys.argv else ""
            for a in sys.argv:
                if a.startswith("--days="):
                    arg = a.split("=", 1)[1]
            try:
                days = int(arg)
            except (TypeError, ValueError):
                days = 45
    horizon = datetime.now(TR) + timedelta(days=days)

    events, channels_meta, errors = {}, {}, []

    def _one_channel(slug):
        try:
            rows, meta = fetch_channel(slug)
            return slug, rows, meta, None
        except Exception as e:
            return slug, None, None, e

    with ThreadPoolExecutor(max_workers=CHANNEL_WORKERS) as ex:
        results = list(ex.map(_one_channel, CHANNELS))
    for slug, rows, meta, err in results:
        if err is not None:
            errors.append(f"{slug}: {err}")
            print(f"[hata] {slug}: {err}", file=sys.stderr)
            continue
        channels_meta.update({m["name"]: m for m in meta.values()})
        for r in rows:
            if r["league"] in PROGRAM_LEAGUES:
                continue
            try:
                when = datetime.strptime(r["dt"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=TR)
            except Exception:
                continue
            if when > horizon:
                continue
            r["iso"] = when.isoformat()
            events[r["id"]] = r
        print(f"{slug}: {len(rows)} satır", file=sys.stderr)

    # ---- futbol takım kataloğu: fikstürler -------------------------------
    teams, fixtures = [], []
    only_teams = "--teams-only" in sys.argv
    quick = "--quick" in sys.argv
    no_merge = "--no-merge" in sys.argv
    hedef = data_path()

    def _load_prev():
        try:
            with open(hedef, encoding="utf-8") as f:
                prev = json.load(f)
            return prev if isinstance(prev, dict) else {}
        except Exception:
            return {}

    prev = _load_prev() if not no_merge else {}

    def _fresh(iso):
        """Gelecekteki satırlar günceldir; geçmiş satırları her koşuda at."""
        try:
            return datetime.fromisoformat(iso) >= datetime.now(TR) - timedelta(hours=3)
        except Exception:
            return False

    if quick:
        # eski takım kataloğu aynen korunur
        teams = prev.get("teams") or []
        fixtures = prev.get("fixtures") or []
    if not only_teams:
        def _one_team(team):
            try:
                rows, info, skipped = fetch_team(team)
                return team, rows, info, None
            except Exception as e:
                return team, None, None, e

        with ThreadPoolExecutor(max_workers=TEAM_WORKERS) as ex:
            team_results = list(ex.map(_one_team, FOOTBALL_TEAMS))
        for team, rows, info, terr in team_results:
            if terr is not None:
                errors.append(f"takım {team['slug']}: {terr}")
                print(f"[hata] takım {team['slug']}: {terr}", file=sys.stderr)
                continue
            info = info or {}
            leagues = info.get("leagues") or []
            team_rows = []
            for r in rows:
                try:
                    when = datetime.strptime(r["dt"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=TR)
                except Exception:
                    continue
                if when > horizon:
                    continue
                r["iso"] = when.isoformat()
                team_rows.append(r)
            team_rows.sort(key=lambda x: x["iso"])
            counts = {}
            for r in team_rows:
                counts[r["league"]] = counts.get(r["league"], 0) + 1
            if team["league"] in counts:
                main_league = team["league"]
            elif counts:
                main_league = max(counts, key=counts.get)
            else:
                main_league = team["league"]
            fixtures.extend(team_rows)
            teams.append({
                "slug": team["slug"],
                "name": team["name"],
                "league": main_league,
                "logo": info.get("logo") or "",
                "leagues": leagues,
                "matchCount": len({r["eventId"] for r in team_rows}),
                "next": team_rows[0]["iso"] if team_rows else "",
            })
            print(f"takım {team['slug']}: {len(team_rows)} yayın", file=sys.stderr)
        teams.sort(key=lambda t: t["name"])

    # ---- birleştirme: hata veren kanal/takımın eski satırları kaybolmasın ----
    if not only_teams and not quick:
        for e in prev.get("events") or []:
            if e.get("iso") and _fresh(e["iso"]) and e.get("id") not in events:
                events[e["id"]] = e
    if only_teams:
        channels_meta = prev.get("channels") or {}
        for e in prev.get("events") or []:
            if e.get("iso") and _fresh(e["iso"]):
                events[e.get("id")] = e
    elif not quick:
        have = {t["slug"] for t in teams}
        for t in prev.get("teams") or []:
            if t.get("slug") not in have:
                teams.append(t)
                have.add(t["slug"])
        fids = {r.get("id") for r in fixtures}
        for r in prev.get("fixtures") or []:
            if r.get("id") not in fids and r.get("iso") and _fresh(r["iso"]):
                fixtures.append(r)
        teams.sort(key=lambda t: t["name"])

    out = {
        "generatedAt": datetime.now(TR).isoformat(),
        "source": "sporekrani.com kanal yayın akışları ve takım fikstürleri",
        "horizonDays": days,
        "channels": channels_meta,
        "events": sorted(events.values(), key=lambda x: (x["iso"], x["channel"])),
        "teams": teams,
        "fixtures": sorted(fixtures, key=lambda x: (x["iso"], x["team"])),
        "errors": errors,
    }
    out["notifications"] = upcoming_notifications(out)
    # yarıya yazma: önce geçici dosya, sonra yerine koy
    tmp = hedef + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    os.replace(tmp, hedef)
    print(f"\n{len(out['events'])} yayın, {len(out['teams'])} futbol takımı, "
          f"{len(out['fixtures'])} fikstür satırı -> veri.json")
    if errors:
        print("Hatalar:", *errors, sep="\n  ")
    return out


if __name__ == "__main__":
    main()

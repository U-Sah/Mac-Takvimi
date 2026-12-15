# -*- coding: utf-8 -*-
"""
Yaklaşan maç bildirimi e-postası.

    python mail.py                      # veri.json'daki "1 saate girecek maçlar" listesini gönderir
    python mail.py --to a@b.com         # alıcıyı değiştirir
    python mail.py --dry-run            # sadece e-postayı yazar, göndermez

    python mail.py --daily              # günün tüm futbol programı
    python mail.py --no-empty           # maç yoksa gönderme (rutinler için)
    python mail.py --check              # SMTP girişi dene, e-posta gönderme

Gönderim için ortam değişkenleri (Gmail uygulama şifresi):
    SMTP_USER=hesap@gmail.com
    SMTP_PASS=uygulama-sifresi
    SMTP_HOST (varsayılan smtp.gmail.com), SMTP_PORT (varsayılan 465 = SSL)
Değişkenler ortamda yoksa Windows kullanıcı düzeyinden (setx) okunur.
"""
import argparse
import base64
import json
import os
import smtplib
import socket
import ssl
import sys
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr

TR = timezone(timedelta(hours=3))
DEFAULT_TO = "ugursah@windowslive.com"
TAG_NAMES = {"bein": "beIN Connect", "tv+": "TV+", "ssport": "S Sport",
             "trt": "TRT", "tabii": "tabii"}



def _read(sock_file):
    line = sock_file.readline().decode(errors="replace").strip()
    while len(line) > 3 and line[3:4] == "-":
        line = sock_file.readline().decode(errors="replace").strip()
    return line


def raw_send(host, port, user, token, msg):
    """XOAUTH2 ile elle SMTP gönderimi (Gmail uygulama şifresi kullanmadan).

    SMTP_XOAUTH2, Gmail'in izin verdiği bir erişim belirteci (access token) olmalı.
    """
    ctx = ssl.create_default_context()
    sock = ctx.wrap_socket(socket.create_connection((host, port), timeout=45),
                           server_hostname=host)
    f = sock.makefile("rwb", buffering=0)

    def cmd(line, show=False):
        f.write(line.encode() + b"\r\n")
        return _read(f)

    _read(f)                                   # banner
    cmd("EHLO mac-takvimi")
    auth = base64.b64encode(f"user={user}\x01auth=Bearer {token}\x01\x01".encode()).decode()
    resp = cmd("AUTH XOAUTH2 " + auth)
    if not resp.startswith("235"):
        sock.close()
        sys.exit(f"XOAUTH2 girişi reddedildi: {resp[:160]}")
    cmd(f"MAIL FROM:<{user}>")
    rcpt = cmd(f"RCPT TO:<{msg['To']}>")
    if not rcpt.startswith("25"):
        sock.close()
        sys.exit(f"Alıcı reddedildi: {rcpt[:160]}")
    cmd("DATA")
    body = msg.as_bytes()
    # nokta ile başlayan satırları kaçır, sonuna bitiş işareti koy
    body = b"\r\n".join((b"." + ln if ln.startswith(b".") else ln) for ln in body.split(b"\r\n"))
    f.write(body + b"\r\n.\r\n")
    print(_read(f)[:120])
    cmd("QUIT")
    sock.close()

TAG_STYLE = {
    "bein":   ("#7c5cff", "beIN Connect"),
    "tv+":    ("#2fb8ff", "TV+"),
    "ssport": ("#f97316", "S Sport"),
    "trt":    ("#e8434f", "TRT"),
    "tabii":  ("#ff6b6b", "tabii"),
}


def football_items(data, minutes=60):
    """Yalnız futbol maçları: başlamasına `minutes` kalan yayınlar, maç başına tek satır."""
    items = data.get("notifications")
    if items is None:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from fetch import upcoming_notifications
        items = upcoming_notifications(data, minutes)
    return [m for m in items if (m.get("sport") or "").lower() == "futbol"]


GUNLER = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]


def gunluk_items(data, gun=None):
    """Belirtilen günün (varsayılan: bugün) futbol yayınları, saat sırasıyla."""
    simdi = datetime.now(TR)
    hedef = gun or simdi.date()
    items = []
    for e in data.get("events", []):
        if (e.get("sport") or "").lower() != "futbol":
            continue
        d = datetime.fromisoformat(e["iso"])
        if d.date() != hedef:
            continue
        items.append(e)
    items.sort(key=lambda e: e["iso"])
    # aynı maç + aynı saat tek satır, kanallar birleşik
    merged = {}
    for e in items:
        key = (e.get("eventId") or e["name"], e["iso"])
        g = merged.get(key)
        if not g:
            merged[key] = {
                "name": e["name"], "league": e.get("league", ""), "iso": e["iso"],
                "channels": [e["channel"]] if e.get("channel") else [],
                "tags": set(e.get("tags") or []),
                "stadium": e.get("stadium", ""), "city": e.get("city", ""),
            }
        else:
            if e.get("channel") and e["channel"] not in g["channels"]:
                g["channels"].append(e["channel"])
            g["tags"].update(e.get("tags") or [])
    out = list(merged.values())
    for g in out:
        g["tags"] = sorted(g["tags"])
        g["minutes"] = round((datetime.fromisoformat(g["iso"]) - simdi).total_seconds() / 60)
    return out, hedef


def _badges(tags):
    out = ""
    for t in tags or []:
        color, label = TAG_STYLE.get(t, ("#8b98a8", t))
        out += ('<span style="display:inline-block;background:%s1f;color:%s;'
                'border:1px solid %s66;border-radius:6px;padding:2px 7px;'
                'font-size:11px;font-weight:600;margin-right:4px">%s</span>' % (color, color, color, label))
    return out


def build_html(items, minutes, gen):
    if items:
        head = ('<div style="font-size:13px;color:#8b98a8;margin:0 0 14px">'
                'Başlamasına <b style="color:#e8edf3">%d dakika</b> veya daha az kalan '
                '<b style="color:#e8edf3">%d futbol maçı</b></div>' % (minutes, len(items)))
        rows = ""
        for m in items:
            d = datetime.fromisoformat(m["iso"])
            saat = d.strftime("%H:%M")
            gun = d.strftime("%d.%m")
            kanal = " / ".join(m["channels"]) or "—"
            kalan = m["minutes"]
            acil = kalan <= 15
            accent = TAG_STYLE.get((m["tags"] or ["bein"])[0], ("#2a3546", ""))[0]
            rows += """
            <tr>
              <td style="padding:12px 10px 12px 0;vertical-align:top;width:62px">
                <div style="font-size:19px;font-weight:800;color:#e8edf3;letter-spacing:.3px">%s</div>
                <div style="font-size:11px;color:#8b98a8">%s</div>
              </td>
              <td style="padding:12px 0 12px 12px;vertical-align:top;border-left:3px solid %s">
                <div style="font-size:15px;font-weight:700;color:#e8edf3;line-height:1.25">%s</div>
                <div style="font-size:12.5px;color:#8b98a8;margin-top:3px">%s &middot; %s</div>
                <div style="margin-top:7px">%s</div>
              </td>
              <td style="padding:12px 0 12px 10px;vertical-align:top;text-align:right;white-space:nowrap">
                <span style="display:inline-block;background:%s;color:%s;border:1px solid %s;
                  border-radius:999px;padding:4px 10px;font-size:12px;font-weight:700">%d dk</span>
              </td>
            </tr>""" % (
                saat, gun, accent,
                m["name"], m["league"], kanal, _badges(m["tags"]),
                "#ff4d4f22" if acil else "#39d98a1f",
                "#ff7b7d" if acil else "#4ee89b",
                "#ff4d4f66" if acil else "#39d98a55",
                kalan)
        table = ('<table role="presentation" width="100%" cellpadding="0" cellspacing="0">'
                 + rows + '</table>')
        title = "⏰ %d futbol maçı 1 saat içinde başlıyor" % len(items)
        pre = "%d futbol maçı 1 saat içinde başlıyor:" % len(items)
    else:
        head = ('<div style="font-size:13px;color:#8b98a8;margin:0 0 8px">'
                'Önümüzdeki %d dakika içinde başlayacak futbol maçı yok.</div>' % minutes)
        table = ('<div style="padding:18px;border:1px dashed #2a3546;border-radius:10px;'
                 'color:#8b98a8;font-size:13px;text-align:center">Şu an sahada maç yok.</div>')
        title = "1 saat içinde futbol maçı yok"
        pre = "1 saat içinde başlayacak futbol maçı yok."

    html = """<!doctype html>
<html><body style="margin:0;padding:0;background:#0f1216">
<div style="display:none;max-height:0;overflow:hidden">%(pre)s</div>
<table role="presentation" width="100&#37;" cellpadding="0" cellspacing="0" style="background:#0f1216">
 <tr><td align="center" style="padding:22px 12px">
  <table role="presentation" width="600" cellpadding="0" cellspacing="0"
         style="width:600px;max-width:100&#37;;background:#161b22;border:1px solid #263040;border-radius:14px;
                font-family:'Segoe UI',system-ui,-apple-system,Roboto,Arial,sans-serif;color:#e8edf3">
   <tr><td style="padding:18px 22px;border-bottom:1px solid #263040">
     <div style="font-size:16px;font-weight:800;letter-spacing:.3px">⚽ Maç Takvimi</div>
     <div style="font-size:12px;color:#8b98a8;margin-top:2px">beIN Connect · TV+ · S Sport · TRT</div>
   </td></tr>
   <tr><td style="padding:18px 22px 4px">
     <div style="font-size:17px;font-weight:800;margin:0 0 6px">%(title)s</div>
     %(head)s
   </td></tr>
   <tr><td style="padding:4px 22px 18px">%(table)s</td></tr>
   <tr><td style="padding:14px 22px 20px;border-top:1px solid #263040;font-size:11.5px;color:#63707f;line-height:1.6">
     Saatler Türkiye saatidir (GMT+3) · veri zamanı: %(gen)s<br>
     Yayıncı son dakikada kanal/saat değiştirebilir — maç günü uygulamadan teyit et.
   </td></tr>
  </table>
 </td></tr>
</table>
</body></html>""" % {"pre": pre, "title": title, "head": head, "table": table.replace("%", "&#37;"), "gen": gen}
    return title, pre, html


def build_html_gunluk(items, gun, gen):
    tarih = "%02d.%02d.%04d %s" % (gun.day, gun.month, gun.year, GUNLER[gun.weekday()])
    if items:
        head = ('<div style="font-size:13px;color:#8b98a8;margin:0 0 14px">'
                '<b style="color:#e8edf3">%s</b> günü yayınlanan '
                '<b style="color:#e8edf3">%d futbol maçı</b></div>' % (tarih, len(items)))
        rows = ""
        for m in items:
            d = datetime.fromisoformat(m["iso"])
            saat = d.strftime("%H:%M")
            kanal = " / ".join(m["channels"]) or "—"
            kalan = m["minutes"]
            gecti = kalan < 0
            if gecti:
                renk_bg, renk, kenar, etiket = "#39424f33", "#8b98a8", "#39424f88", "bitti/oynuyor"
            elif kalan <= 60:
                renk_bg, renk, kenar, etiket = "#ff4d4f22", "#ff7b7d", "#ff4d4f66", "%d dk" % kalan
            else:
                renk_bg, renk, kenar, etiket = "#39d98a1f", "#4ee89b", "#39d98a55", "%d dk" % kalan
            accent = TAG_STYLE.get((m["tags"] or ["bein"])[0], ("#2a3546", ""))[0]
            yer = " · ".join(x for x in (m.get("stadium"), m.get("city")) if x)
            rows += """
            <tr>
              <td style="padding:12px 10px 12px 0;vertical-align:top;width:62px">
                <div style="font-size:19px;font-weight:800;color:%s;letter-spacing:.3px">%s</div>
              </td>
              <td style="padding:12px 0 12px 12px;vertical-align:top;border-left:3px solid %s">
                <div style="font-size:15px;font-weight:700;color:%s;line-height:1.25">%s</div>
                <div style="font-size:12.5px;color:#8b98a8;margin-top:3px">%s &middot; %s</div>
                %s
                <div style="margin-top:7px">%s</div>
              </td>
              <td style="padding:12px 0 12px 10px;vertical-align:top;text-align:right;white-space:nowrap">
                <span style="display:inline-block;background:%s;color:%s;border:1px solid %s;
                  border-radius:999px;padding:4px 10px;font-size:12px;font-weight:700">%s</span>
              </td>
            </tr>""" % (
                "#63707f" if gecti else "#e8edf3", saat,
                accent,
                "#63707f" if gecti else "#e8edf3", m["name"],
                m.get("league", ""), kanal,
                ('<div style="font-size:11.5px;color:#63707f;margin-top:2px">%s</div>' % yer) if yer else "",
                _badges(m["tags"]),
                renk_bg, renk, kenar, etiket)
        table = ('<table role="presentation" width="100&#37;" cellpadding="0" cellspacing="0">'
                 + rows + '</table>')
        title = "📅 Günün maç programı · %d maç" % len(items)
        pre = "%s: %d futbol maçı" % (tarih, len(items))
        konu = "📅 Bugünün maç programı — %d futbol maçı (%s)" % (len(items), tarih[0:5])
    else:
        head = ('<div style="font-size:13px;color:#8b98a8;margin:0 0 8px">'
                '<b style="color:#e8edf3">%s</b> için kayıtlı futbol yayını yok.</div>' % tarih)
        table = ('<div style="padding:18px;border:1px dashed #2a3546;border-radius:10px;'
                 'color:#8b98a8;font-size:13px;text-align:center">Bugün maç yok.</div>')
        title = "📅 Bugün maç yok"
        pre = "%s: futbol maçı yok" % tarih
        konu = "📅 Bugün maç yok (%s)" % tarih[0:5]

    html = """<!doctype html>
<html><body style="margin:0;padding:0;background:#0f1216">
<div style="display:none;max-height:0;overflow:hidden">%(pre)s</div>
<table role="presentation" width="100&#37;" cellpadding="0" cellspacing="0" style="background:#0f1216">
 <tr><td align="center" style="padding:22px 12px">
  <table role="presentation" width="600" cellpadding="0" cellspacing="0"
         style="width:600px;max-width:100&#37;;background:#161b22;border:1px solid #263040;border-radius:14px;
                font-family:'Segoe UI',system-ui,-apple-system,Roboto,Arial,sans-serif;color:#e8edf3">
   <tr><td style="padding:18px 22px;border-bottom:1px solid #263040">
     <div style="font-size:16px;font-weight:800;letter-spacing:.3px">⚽ Maç Takvimi</div>
     <div style="font-size:12px;color:#8b98a8;margin-top:2px">beIN Connect · TV+ · S Sport · TRT</div>
   </td></tr>
   <tr><td style="padding:18px 22px 4px">
     <div style="font-size:17px;font-weight:800;margin:0 0 6px">%(title)s</div>
     %(head)s
   </td></tr>
   <tr><td style="padding:4px 22px 18px">%(table)s</td></tr>
   <tr><td style="padding:14px 22px 20px;border-top:1px solid #263040;font-size:11.5px;color:#63707f;line-height:1.6">
     Saatler Türkiye saatidir (GMT+3) · veri zamanı: %(gen)s<br>
     Yayıncı son dakikada kanal/saat değiştirebilir — maç günü uygulamadan teyit et.
   </td></tr>
  </table>
 </td></tr>
</table>
</body></html>""" % {"pre": pre, "title": title, "head": head, "table": table, "gen": gen}
    return konu, pre, html


def build_daily_message(data, to_addr, gun=None):
    items, hedef = gunluk_items(data, gun)
    gen = datetime.fromisoformat(data["generatedAt"]).strftime("%d.%m.%Y %H:%M")
    konu, pre, html = build_html_gunluk(items, hedef, gen)

    lines = [pre, ""]
    if items:
        for m in items:
            saat = datetime.fromisoformat(m["iso"]).strftime("%H:%M")
            kanal = " / ".join(m["channels"]) or "—"
            tags = ", ".join(TAG_NAMES.get(t, t) for t in m["tags"]) or "—"
            lines.append("• %s — %s (%s)" % (saat, m["name"], m.get("league", "")))
            lines.append("    Kanal: %s  |  Platform: %s" % (kanal, tags))
    body = "\n".join(lines) + (
        "\n\n—\nMaç Takvimi · veri zamanı: %s\n"
        "Saatler Türkiye saatidir. Yayıncı son dakikada değiştirebilir.\n" % gen)

    msg = EmailMessage()
    msg["Subject"] = konu
    msg["From"] = formataddr(("Maç Takvimi", os.environ.get("SMTP_USER", "mac-takvimi@localhost")))
    msg["To"] = to_addr
    msg.set_content(body)
    msg.add_alternative(html, subtype="html")
    return msg


def build_message(data, to_addr, minutes=60):
    items = football_items(data, minutes)
    gen = datetime.fromisoformat(data["generatedAt"]).strftime("%d.%m.%Y %H:%M")
    subject, pre, html = build_html(items, minutes, gen)

    # düz metin (HTML göstermeyen istemciler için)
    if items:
        lines = [pre, ""]
        for m in items:
            saat = datetime.fromisoformat(m["iso"]).strftime("%H:%M")
            kanal = " / ".join(m["channels"]) or "—"
            tags = ", ".join(TAG_NAMES.get(t, t) for t in m["tags"]) or "—"
            lines.append("• %s — %s (%s)" % (saat, m["name"], m["league"]))
            lines.append("    Kanal: %s  |  Platform: %s  |  %d dk sonra" % (kanal, tags, m["minutes"]))
    else:
        lines = [pre]
    body = "\n".join(lines) + (
        "\n\n—\nMaç Takvimi · veri zamanı: %s\n"
        "Saatler Türkiye saatidir. Yayıncı son dakikada değiştirebilir.\n" % gen)

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr(("Maç Takvimi", os.environ.get("SMTP_USER", "mac-takvimi@localhost")))
    msg["To"] = to_addr
    msg.set_content(body)
    msg.add_alternative(html, subtype="html")
    return msg


def _raw_login_probe(host, port, user, pw):
    """smtplib baglantiyi kaybettiginde gercek SMTP yanitini (or. 535 BadCredentials) alir."""
    import socket
    try:
        ctx = ssl.create_default_context()
        raw = socket.create_connection((host, port), timeout=20)
        if port == 465:
            raw = ctx.wrap_socket(raw, server_hostname=host)
        s = raw
        s.settimeout(20)
        f = s.makefile("rb")

        def read():
            out = []
            while True:
                line = f.readline().decode("utf-8", "replace").rstrip("\r\n")
                out.append(line)
                if len(line) < 4 or line[3] != "-":
                    break
            return out

        read()
        s.sendall(b"EHLO localhost\r\n"); read()
        if port != 465:
            s.sendall(b"STARTTLS\r\n"); read()
            s = ctx.wrap_socket(s, server_hostname=host); s.settimeout(20)
            f = s.makefile("rb")
            s.sendall(b"EHLO localhost\r\n"); read()
        s.sendall(b"AUTH LOGIN\r\n"); read()
        s.sendall(base64.b64encode(user.encode()) + b"\r\n"); read()
        s.sendall(base64.b64encode(pw.encode()) + b"\r\n")
        res = read()[-1]
        try:
            s.close()
        except Exception:
            pass
        return res
    except Exception as e:
        return "%s: %s" % (type(e).__name__, e)


def check_login():
    """SMTP girişini dener; e-posta göndermez. (ok, mesaj) döndürür."""
    _load_user_env()
    user = os.environ.get("SMTP_USER")
    pw = (os.environ.get("SMTP_PASS") or "").replace(" ", "")
    if not user or not pw:
        return False, "SMTP_USER / SMTP_PASS tanımlı değil (setx ile tanımla)."
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    port = int(os.environ.get("SMTP_PORT", "465"))
    ctx = ssl.create_default_context()
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=30, context=ctx) as s:
                s.login(user, pw)
        else:
            with smtplib.SMTP(host, port, timeout=30) as s:
                s.ehlo(); s.starttls(context=ctx); s.ehlo(); s.login(user, pw)
        return True, "Giriş başarılı: %s üzerinden %s:%d" % (user, host, port)
    except smtplib.SMTPAuthenticationError as e:
        d = e.smtp_error.decode(errors="replace") if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
        if "BadCredentials" in d or "5.7.8" in d:
            return False, ("Giriş reddedildi (%s).\nGoogle bu kullanıcı adı + şifre çiftini kabul etmedi: "
                           "SMTP_PASS, %s hesabı için myaccount.google.com/apppasswords'ten üretilmiş 16 haneli "
                           "uygulama şifresi olmalı (normal şifre değil); iptal edilmişse yenisini üret."
                           % (d[:90], user))
        return False, "Giriş reddedildi (%s). Uygulama şifresi gerekli (normal şifre çalışmaz)." % d[:120]
    except smtplib.SMTPServerDisconnected as e:
        # Bazı ağlarda Gmail AUTH'u sunucu tarafında kapatıp bağlantıyı düşürüyor.
        # Aynı kimlik bilgileriyle ham (raw) deneme yapıp gerçek sebebi ayır.
        raw = _raw_login_probe(host, port, user, pw)
        if raw.startswith("535"):
            return False, ("Giriş reddedildi (%s).\nGoogle bu kullanıcı adı + şifre çiftini kabul etmedi: "
                           "SMTP_PASS, %s hesabı için myaccount.google.com/apppasswords'ten üretilmiş 16 haneli "
                           "uygulama şifresi olmalı (normal şifre değil); iptal edilmişse yenisini üret."
                           % (raw[:90], user))
        return False, "Bağlantı koptu (%s); ham deneme: %s" % (e, raw[:120])
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e)


def _load_user_env():
    """SMTP_* değişkenleri yoksa Windows kullanıcı düzeyinden (setx) oku."""
    if os.environ.get("SMTP_USER") and os.environ.get("SMTP_PASS"):
        return
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            for name in ("SMTP_USER", "SMTP_PASS", "SMTP_HOST", "SMTP_PORT"):
                if os.environ.get(name):
                    continue
                try:
                    val, _ = winreg.QueryValueEx(k, name)
                    if val:
                        os.environ[name] = val
                except FileNotFoundError:
                    pass
    except Exception:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", default=os.environ.get("SMTP_TO") or DEFAULT_TO)
    ap.add_argument("--minutes", type=int, default=60)
    ap.add_argument("--data", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "veri.json"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--daily", action="store_true", help="bugünün tüm futbol programını gönder")
    ap.add_argument("--gun", default=None, help="YYYY-MM-DD (varsayılan: bugün)")
    ap.add_argument("--no-empty", action="store_true", help="maç yoksa e-posta gönderme")
    ap.add_argument("--check", action="store_true", help="SMTP girişini dene, gönderme")
    ap.add_argument("--state-dir", default=None,
                    help="günlük e-postanın 'bugün gönderildi' kaydını tutacağı klasör "
                         "(varsayılan: veri.json'un yanındaki .state)")
    ap.add_argument("--force", action="store_true", help="günlük e-posta bugün gönderilmiş olsa da tekrar gönder")
    a = ap.parse_args()

    if a.check:
        ok, msg = check_login()
        print(("OK: " if ok else "HATA: ") + msg)
        sys.exit(0 if ok else 1)

    _load_user_env()
    with open(a.data, encoding="utf-8") as f:
        data = json.load(f)
    if a.daily or a.gun:
        gun = datetime.strptime(a.gun, "%Y-%m-%d").date() if a.gun else None
        msg = build_daily_message(data, a.to, gun)
    else:
        msg = build_message(data, a.to, a.minutes)

    if a.no_empty:
        n = len(gunluk_items(data, datetime.strptime(a.gun, "%Y-%m-%d").date() if a.gun else None)[0]) \
            if (a.daily or a.gun) else len(football_items(data, a.minutes))
        if n == 0:
            print("Maç yok — e-posta gönderilmedi (--no-empty).")
            return

    # aynı gün ikinci kez günlük e-posta gönderme (GitHub yedek cron / elle tetikleme)
    if (a.daily or a.gun) and not a.force and not a.dry_run:
        state_dir = a.state_dir or os.path.join(os.path.dirname(os.path.abspath(a.data)), ".state")
        try:
            os.makedirs(state_dir, exist_ok=True)
            marker = os.path.join(state_dir, "gunluk-%s.done" % datetime.now(TR).strftime("%Y-%m-%d"))
            if os.path.exists(marker):
                print("Bugünün günlük e-postası zaten gönderildi (%s) — tekrar gönderilmedi." % os.path.basename(marker))
                return
        except Exception:
            marker = None
    else:
        marker = None

    if a.dry_run:
        print("Kime:", msg["To"])
        print("Konu:", msg["Subject"])
        print("-" * 60)
        print(msg.get_body(("plain",)).get_content())
        html_part = msg.get_body(("html",))
        if html_part:
            out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mail-onizleme.html")
            with open(out, "w", encoding="utf-8") as f:
                f.write(html_part.get_content())
            print("\nHTML önizleme: " + out)
        return

    send_message(msg)
    if marker:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(marker)), exist_ok=True)
            with open(marker, "w", encoding="utf-8") as f:
                f.write(datetime.now(TR).isoformat())
            print("İşaretlendi:", os.path.basename(marker))
        except Exception as e:
            print("Uyarı: durum dosyası yazılamadı (%s)" % e)


def send_message(msg, marker=None):
    _load_user_env()
    user = os.environ.get("SMTP_USER")
    pw = (os.environ.get("SMTP_PASS") or "").replace(" ", "")
    if not user or not pw:
        if os.environ.get("GITHUB_ACTIONS"):
            sys.exit("SMTP_USER / SMTP_PASS tanımlı değil — e-posta gönderilemedi.\n"
                     "GitHub'da: Settings > Secrets and variables > Actions > New repository secret ile "
                     "SMTP_USER ve SMTP_PASS (Gmail uygulama şifresi) ekle; iş akışında env: altında "
                     "${{ secrets.SMTP_USER }} / ${{ secrets.SMTP_PASS }} olarak geçir.")
        sys.exit("SMTP_USER / SMTP_PASS tanımlı değil — e-posta gönderilemedi.\n"
                 "Önce şu komutlarla tanımla (kalıcı, kullanıcı düzeyinde):\n"
                 '  setx SMTP_USER hesap@gmail.com\n  setx SMTP_PASS "uygulama-sifresi"')
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    port = int(os.environ.get("SMTP_PORT", "465"))
    if os.environ.get("SMTP_XOAUTH2"):
        raw_send(host, port, user, pw, msg)
        print(f"Gönderildi (XOAUTH2) -> {msg['To']} | {msg['Subject']}")
        return
    ctx = ssl.create_default_context()
    try:
        # Gmail: 465 + SSL en sorunsuz yol (587/STARTTLS bazı ağlarda resetleniyor)
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=45, context=ctx) as s:
                s.login(user, pw)
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=45) as s:
                s.ehlo()
                s.starttls(context=ctx)
                s.ehlo()
                s.login(user, pw)
                s.send_message(msg)
    except smtplib.SMTPAuthenticationError as e:
        detail = e.smtp_error.decode(errors="replace") if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
        hint = ""
        if "BadCredentials" in detail or "5.7.8" in detail:
            hint = ("\nGoogle bu kullanıcı adı + şifre çiftini kabul etmedi. Kontrol: "
                    "1) SMTP_USER hesabın tam adresi mi (ör. ad@gmail.com)? "
                    "2) SMTP_PASS, o hesap için myaccount.google.com/apppasswords'ten üretilmiş "
                    "16 haneli UYGULAMA ŞİFRESİ mi (normal şifre değil)? "
                    "3) Uygulama şifresi iptal edilmiş veya hesabın 2 adımlı doğrulaması kapatılmış olabilir — "
                    "yenisini üretip SMTP_PASS'i güncelle. "
                    "Hesap askıya alınmışsa myaccount.google.com/security adresinde uyarı görünür.")
        if "InvalidSecondFactor" in detail or "5.7.9" in detail:
            hint = ("\nGmail bu şifreyi kabul etmedi: bu bir uygulama şifresi değil, normal hesap şifresi gibi görünüyor. "
                    "Google Hesabı > Güvenlik > 2 Adımlı Doğrulama açık olmalı; sonra "
                    "'Uygulama şifreleri' sayfasından üretilen 16 haneli kod (4x4 harf grubu) kullanılmalı.")
        sys.exit(f"Giriş reddedildi ({detail[:120]}).{hint}")
    except smtplib.SMTPServerDisconnected as e:
        # Bazı ağlarda Gmail AUTH'u kapatıp bağlantıyı düşürür; ham denemeyle gerçek kodu al
        raw = _raw_login_probe(host, port, user, pw)
        if raw.startswith("535"):
            sys.exit("Giriş reddedildi (%s).\nGoogle bu kullanıcı adı + şifre çiftini kabul etmedi: "
                     "SMTP_PASS, %s hesabı için myaccount.google.com/apppasswords'ten üretilmiş 16 haneli "
                     "uygulama şifresi olmalı (normal şifre değil); iptal edilmişse yenisini üret."
                     % (raw[:90], user))
        sys.exit(f"Sunucu bağlantıyı kesti ({e}).\nHam SMTP denemesi: {raw[:150]}")
    print(f"Gönderildi -> {msg['To']} | {msg['Subject']}")


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""Уведомления о завершении долгих операций: всплывающее окно Windows и сообщение в Telegram.

Ничего не бросает наружу: сбой уведомления не должен ронять задание. Telegram включается только если заданы
токен бота и чат; отправка идёт на api.telegram.org (текст сообщения не содержит имён файлов)."""
import json
import os
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request

TOAST_PS = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$n = $t.GetElementsByTagName('text')
$n.Item(0).AppendChild($t.CreateTextNode($env:HOVA_TITLE)) | Out-Null
$n.Item(1).AppendChild($t.CreateTextNode($env:HOVA_TEXT)) | Out-Null
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($t))
"""


def windows_toast(title, text):
    """-> (ok, ошибка)"""
    if os.name != "nt":
        return False, "доступно только в Windows"
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", TOAST_PS],
                           env=dict(os.environ, HOVA_TITLE=title, HOVA_TEXT=text), capture_output=True, timeout=20,
                           creationflags=0x08000000)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    if r.returncode != 0:
        return False, (r.stderr or r.stdout).decode("utf-8", "replace").strip()[:200] or "код %d" % r.returncode
    return True, ""


def telegram(token, chat, title, text):
    """-> (ok, ошибка)"""
    if not token or not chat:
        return False, "не заданы токен бота и чат"
    url = "https://api.telegram.org/bot%s/sendMessage" % urllib.parse.quote(token, safe=":")
    body = urllib.parse.urlencode({"chat_id": chat, "text": "%s\n%s" % (title, text)}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body), timeout=15) as r:
            ok = json.loads(r.read().decode("utf-8")).get("ok")
        return bool(ok), "" if ok else "Telegram отклонил сообщение"
    except urllib.error.HTTPError as e:
        return False, "Telegram: HTTP %d (проверьте токен и чат)" % e.code
    except (OSError, ValueError) as e:
        return False, str(e)


def send(cfg, title, text, wait=False):
    """Отправить по всем включённым каналам. wait=True - дождаться и вернуть {канал: (ok, ошибка)}."""
    results = {}

    def work():
        if cfg.notify_windows:
            results["windows"] = windows_toast(title, text)
        if cfg.notify_telegram_token and cfg.notify_telegram_chat:
            results["telegram"] = telegram(cfg.notify_telegram_token, cfg.notify_telegram_chat, title, text)

    if wait:
        work()
        return results
    threading.Thread(target=work, daemon=True, name="notify").start()
    return None

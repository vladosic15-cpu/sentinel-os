"""
Сканер безопасности Downloads + Startup.

Ищет:
  • Двойные расширения (pdf.exe, jpg.exe, txt.vbs...)
  • Unicode RTLO-подмену
  • Опасные паттерны в скриптах (bat/cmd/ps1/vbs/js)
  • Блокировку доменов безопасности в hosts
  • Подозрительные ключи автозагрузки
  • Процессы из Temp

Публичный API:
    scan() -> List[Threat]
    quarantine(threats) -> (успешно, ошибок)
"""
import os
import shutil
import winreg
from dataclasses import dataclass
from pathlib import Path
from typing import List

from core.logger import log
from core.paths import DOWNLOADS, QUARANTINE_FOLDER


MALICIOUS_PATTERNS = [
    b"powershell -w hidden",
    b"powershell -windowstyle hidden",
    b"downloadstring",
    b"frombase64string",
    b"bitsadmin /transfer",
    b"certutil -urlcache",
    b"set-mppreference -disablerealtime",
    b"vssadmin delete shadows",
    b"reg add hkcu\\software\\microsoft\\windows\\currentversion\\run",
    b"rundll32.exe javascript:",
    b"invoke-webrequest -usebasicparsing",
    b"invoke-expression",
    b"amsiutils",
]

FAKE_EXTENSIONS = [
    ".pdf.exe", ".jpg.exe", ".png.exe", ".docx.exe", ".xlsx.exe",
    ".txt.vbs", ".doc.scr", ".mp3.exe", ".mp4.exe", ".zip.exe",
]

TEMP_EXTENSIONS = {".crdownload", ".part", ".tmp", ".download"}


@dataclass
class Threat:
    path: Path
    reason: str
    severity: str = "WARN"
    can_quarantine: bool = True


def scan() -> List[Threat]:
    threats: List[Threat] = []
    log.sys("[ЗАЩИТА] Старт аудита...")

    _scan_hosts(threats)
    _scan_autostart(threats)
    _scan_processes(threats)
    _scan_files(threats)

    if not threats:
        log.ok("[ЗАЩИТА] Угроз не обнаружено.")
    else:
        log.warn(f"[ЗАЩИТА] Найдено подозрительного: {len(threats)}")
        for t in threats:
            log.warn(f"  ! {t.path.name} → {t.reason}")
    return threats


def _scan_hosts(threats: List[Threat]):
    hosts = Path(r"C:\Windows\System32\drivers\etc\hosts")
    if not hosts.exists():
        return
    try:
        txt = hosts.read_text(encoding="utf-8", errors="ignore").lower()
        for blocked in ("kaspersky", "drweb", "malwarebytes",
                        "virustotal", "avast", "windowsupdate"):
            if blocked in txt and ("127.0.0.1" in txt or "0.0.0.0" in txt):
                threats.append(Threat(
                    path=hosts,
                    reason=f"Блокировка домена безопасности ({blocked})",
                    severity="DANGER",
                    can_quarantine=False,
                ))
                break
    except Exception:
        pass


def _scan_autostart(threats: List[Threat]):
    BAD = ("appdata\\local\\temp", "powershell", "wscript", "cscript", "mshta")
    for root, sub in [
        (winreg.HKEY_CURRENT_USER,  r"Software\Microsoft\Windows\CurrentVersion\Run"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Run"),
    ]:
        try:
            with winreg.OpenKey(root, sub, 0, winreg.KEY_READ) as k:
                for i in range(winreg.QueryInfoKey(k)[1]):
                    name, val, _ = winreg.EnumValue(k, i)
                    v_lower = str(val).lower()
                    if any(s in v_lower for s in BAD):
                        threats.append(Threat(
                            path=Path(str(val)),
                            reason=f"Подозрительный ключ автозагрузки: {name}",
                            severity="DANGER",
                            can_quarantine=False,
                        ))
        except Exception:
            pass


def _scan_processes(threats: List[Threat]):
    try:
        import psutil
    except ImportError:
        return
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            exe = (proc.info["exe"] or "").lower()
            if not exe:
                continue
            if "appdata\\local\\temp" not in exe:
                continue
            if "python" in exe:
                continue
            if not exe.endswith((".exe", ".vbs", ".bat", ".cmd", ".scr")):
                continue
            threats.append(Threat(
                path=Path(exe),
                reason=f"Процесс из Temp [PID {proc.info['pid']}]",
                severity="DANGER",
                can_quarantine=False,
            ))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue


def _scan_files(threats: List[Threat]):
    startup = Path(os.environ.get("APPDATA", "")) / \
              r"Microsoft\Windows\Start Menu\Programs\Startup"
    q_dir = Path(QUARANTINE_FOLDER).resolve()
    scanned = 0

    for root_dir in (DOWNLOADS, startup):
        if not root_dir.exists():
            continue
        for f in root_dir.rglob("*"):
            try:
                if not f.is_file():
                    continue
                if q_dir in f.resolve().parents:
                    continue
                if f.suffix.lower() in TEMP_EXTENSIONS:
                    continue
            except Exception:
                continue

            scanned += 1
            name_low = f.name.lower()

            for bad in FAKE_EXTENSIONS:
                if name_low.endswith(bad):
                    threats.append(Threat(f, f"Двойное расширение ({bad})", "DANGER"))
                    break

            if "\u202e" in f.name:
                threats.append(Threat(f, "Unicode RTLO-подмена", "DANGER"))

            if f.suffix.lower() in (".bat", ".cmd", ".ps1", ".vbs", ".js"):
                try:
                    with open(f, "rb") as fh:
                        content = fh.read(256 * 1024).lower()
                        for pat in MALICIOUS_PATTERNS:
                            if pat in content:
                                threats.append(Threat(
                                    f,
                                    f"Опасный паттерн: {pat.decode('latin1', errors='ignore')}",
                                    "DANGER",
                                ))
                                break
                except Exception:
                    pass

    log.sys(f"[ЗАЩИТА] Проверено объектов: {scanned}")


def quarantine(threats: List[Threat]) -> tuple:
    q_dir = Path(QUARANTINE_FOLDER)
    q_dir.mkdir(parents=True, exist_ok=True)

    ok, err = 0, 0
    for t in threats:
        if not t.can_quarantine:
            continue
        try:
            if not t.path.exists() or not t.path.is_file():
                continue
            target = q_dir / (t.path.name + ".quarantined")
            if target.exists():
                target = q_dir / f"{t.path.name}.{int(os.times().elapsed)}.quarantined"
            shutil.move(str(t.path), str(target))
            ok += 1
            log.ok(f"[ЗАЩИТА] В карантин: {t.path.name}")
        except Exception as e:
            err += 1
            log.error(f"[ЗАЩИТА] Не смог изолировать {t.path.name}: {e}")
    return ok, err
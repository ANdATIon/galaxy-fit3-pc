"""Arayüz ayarları: ayarlar.json içinde kalıcı, eksik anahtarlarda varsayılan."""
import json
from pathlib import Path

DEFAULTS = {
    "dil": "tr",
    # Görünüm
    "tema": "koyu",            # koyu | acik
    "vurgu": "lime",
    "saydamlik": "belirgin",   # kapali | hafif | belirgin
    "genis_menu": False,
    # Sağlık
    "adim_hedefi": 6000,
    # Saat ve hava (son seçimler)
    "bant_dili": "İngilizce (en)",
    "saat_dilimi": "Europe/Brussels",
    "saat24": True,
    "sehir": "Brussels",
    "hava_oto_dk": 0,
    # Eşitleme
    "esitle_saat": True,
    "esitle_takvim": True,
    "esitle_hava": True,
    "esitle_saglik": True,
    "esitleme_onayi": False,   # ilk eşitlemede kapsam onaylandı mı
    "son_esitleme": "",
    "oto_baglan": False,
    "oto_esitle_dk": 0,
    # Uygulama
    "tepsi": False,
    "bildirim": True,
}


class Settings:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.data: dict = {}
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self.data = loaded
        except (OSError, ValueError):
            pass

    def __getitem__(self, key: str):
        default = DEFAULTS[key]
        value = self.data.get(key, default)
        # Elle bozulmuş bir değer uygulamayı düşürmesin.
        return value if type(value) is type(default) else default

    def set(self, key: str, value) -> None:
        if key not in DEFAULTS:
            raise KeyError(key)
        if self.data.get(key) == value:
            return
        self.data[key] = value
        temp = self.path.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            temp.replace(self.path)
        except OSError:
            pass

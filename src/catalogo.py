"""Catálogo de fixes de la API pública de GSP (proyecto hermano). Se guarda en disco para no pedirlo cada vez."""
import json
import urllib.request

from .config import ROOT
from .tooltip import ARMOR_STATS

API = "https://gsp-api.ryushindev.com/api/ace/publico/fixes"
TIPOS = {"Arma primaria": ("arma", "primaria"), "Arma secundaria": ("arma", "secundaria"),
         "Armadura": ("armadura", None)}
STATS = {"dano_min": "ataque mín", "dano_max": "ataque máx", "prob": "puntería", "pierce": "penetración",
         "re_ataque": "repetición", "rango": "rango", "angulo": "ángulo", "peso": "peso",
         "tiempo_disparo": "t. disparo", "drop": "drop", "exp": "experiencia",
         "rep_sp": "recup. SP", "rep_hp": "recup. HP", "rep_dp": "recup. DP",
         "min_adv": "atq. avanzada mín", "max_adv": "atq. avanzada máx",
         "min_std": "atq. standard mín", "max_std": "atq. standard máx",
         "prob_adv": "puntería avanzada", "prob_std": "puntería standard",
         "pierce_adv": "penetración avanzada", "pierce_std": "penetración standard",
         "def_adv": "defensa avanzada", "def_std": "defensa standard",
         "eva_adv": "evasión avanzada", "eva_std": "evasión standard",
         "radar_adv": "radar avanzada", "radar_std": "radar standard",
         "booster": "booster", "vel_proyectil": "vel. proyectil"}


def _cache(tipo_item: str):
    return ROOT / "assets" / "encantar" / f"fixes_{tipo_item}.json"


def load(tipo_item: str, refresh: bool = False) -> list[dict]:
    path = _cache(tipo_item)
    if path.exists() and not refresh:
        return json.loads(path.read_text(encoding="utf-8"))
    items, page, last = [], 1, 1
    while page <= last:
        req = urllib.request.Request(f"{API}?tipo_item={tipo_item}&page={page}&per_page=50",
                                     headers={"User-Agent": "encantador", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as res:
            body = json.load(res)
        items += body["data"]
        last, page = body["meta"]["last_page"], page + 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    return items


def stat_keys(item: dict) -> set[str]:
    """Todo lo que puede dar el fix, contando los bonos."""
    return set(item["stats"]).union(*(b["stats"] for b in item["bonos"]))


def names(items: list[dict], part: str, arma: str | None, stat: str | None = None) -> list[str]:
    """Nombres disponibles como 'prefijo' o 'sufijo' (sin el 'of'), opcionalmente solo los que dan `stat`."""
    field = f"nombre_{part}"
    return sorted({i[field].removeprefix("of ") for i in items
                   if i[field] and i["arma"] == arma and (not stat or stat in stat_keys(i))})


def all_names() -> set[str]:
    """Todos los nombres de fix conocidos, de lo que haya guardado en disco."""
    out = set()
    for tipo in ("arma", "armadura"):
        if _cache(tipo).exists():
            for item in load(tipo):
                out |= {(item[f] or "").removeprefix("of ") for f in ("nombre_prefijo", "nombre_sufijo")}
    return out - {""}


def find(items: list[dict], part: str, arma: str | None, name: str) -> dict | None:
    field, want = f"nombre_{part}", name.strip().lower()
    return next((i for i in items if want and i[field] and i["arma"] == arma
                 and i[field].removeprefix("of ").lower() == want), None)


def fmt(stats: dict) -> str:
    """Texto corto: avanzada y standard con el mismo valor se juntan (la ventana no puede ser ancha)."""
    out = []
    for k, v in stats.items():
        name = STATS.get(k, k)
        other = k[:-4] + ("_std" if k.endswith("_adv") else "_adv")
        if k.endswith(("_adv", "_std")) and stats.get(other) == v:
            if k.endswith("_std"):
                continue
            name = name.replace(" avanzada", "") + " av+std"
        out.append(f"{name} {v:+g}")
    return ", ".join(out)


# stats del catálogo que ya se leen con seguridad en el tooltip -> nombre que usa la meta
VERIFIABLE = {"dano_min": "ataque", "re_ataque": "repeticion", **{k: k for k in ARMOR_STATS}}


def checkable(bonus: dict) -> bool:
    """¿Puedo saber mirando el tooltip si este bono salió?"""
    return any(k in VERIFIABLE for k in bonus["stats"])


def goal_stats(items: list[dict], arma: str | None, chosen: dict) -> dict:
    """chosen = {"prefijo": (nombre, {bonos marcados}), "sufijo": (...)}.
    Devuelve lo que debe leerse en el tooltip: base + bonos marcados, sumando las partes dadas."""
    parts, need = [], set()
    for part, (name, picks) in chosen.items():
        item = find(items, part, arma, name)
        if item is None:
            continue
        values = dict(item["stats"])
        for b in item["bonos"]:
            if b["bono"] in picks:
                need |= {k for k in b["stats"] if k in VERIFIABLE}
                for k, v in b["stats"].items():
                    values[k] = values.get(k, 0) + v
        parts.append(values)
    total = {k: sum(v.get(k, 0) for v in parts) for k in need}
    return {VERIFIABLE[k]: f"{'>=' if v > 0 else '<='}{v:g}" for k, v in total.items() if v}

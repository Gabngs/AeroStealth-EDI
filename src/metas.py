"""Metas del encantador: nombres de prefijo/sufijo y/o condiciones sobre los bonos verdes del arma."""
import difflib
import operator
import re

_OPS = {">=": operator.ge, "<=": operator.le, ">": operator.gt, "<": operator.lt, "==": operator.eq}


def _key(name: str) -> str:
    return re.sub(r"[\W_]", "", re.sub(r"^\s*of\s+", "", name, flags=re.I)).lower().translate(str.maketrans("1l0", "iio"))


def name_matches(want: str | None, got: str, known=()) -> bool:
    """known = nombres del catálogo: si lo leído es exactamente OTRO fix, no cuenta aunque se parezca.
    Una lectura dudosa y parecida sí cuenta: es preferible parar a quitar un fix bueno."""
    if not want:
        return True
    w, g = _key(want), _key(got)
    if not g or w == g:
        return w == g
    if g in {_key(n) for n in known}:
        return False
    return difflib.SequenceMatcher(None, w, g).ratio() >= 0.8


def parse_cond(spec: str) -> tuple[str, float]:
    m = re.fullmatch(r"\s*(>=|<=|==|>|<)\s*(-?\d+(?:\.\d+)?)\s*", str(spec))
    if not m:
        raise ValueError(f"condición inválida: {spec!r} (ej: '>=40', '<=-10')")
    return m.group(1), float(m.group(2))


def stats_fail(goal: dict, w: dict) -> list[str]:
    """Condiciones de números que NO se cumplen (vacío = todas bien).
    Se miran los bonus verdes de la fila; 'ataque' (mín y máx llevan el mismo %) se lee con el primer valor."""
    bad = []
    for key, spec in (goal.get("stats") or {}).items():
        op, ref = parse_cond(spec)
        vals = w["stats"].get(key, [])
        vals = vals[:1] if key == "ataque" else vals
        if not vals or not all(_OPS[op](v, ref) for v in vals):
            bad.append(f"{key} {spec} (leído: {w['stats'].get(key, [])})")
    return bad


def parts_to_reroll(goal: dict, w: dict, known=()) -> list[str]:
    """Qué partes hay que re-tirar. Con nombres pedidos: solo las que no coinciden. Sin nombres: las dos."""
    named = [k for k in ("prefix", "suffix") if goal.get(k)]
    if not named:
        return ["prefix", "suffix"]
    return [k for k in named if not name_matches(goal[k], w[k], known)]


def done(goal: dict, w: dict, known=()) -> tuple[bool, list[str]]:
    """(cumple, motivos): cumple si nombres y números están bien."""
    why = [f"{k} {goal[k]!r} (leído: {w[k] or '-'})" for k in ("prefix", "suffix")
           if goal.get(k) and not name_matches(goal[k], w[k], known)]
    why += stats_fail(goal, w)
    return not why, why

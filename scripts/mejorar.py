"""ENCANTAR (subir de nivel +N) con protección. Proceso APARTE de «fixear» (scripts/encantar.py): no comparten
ventana, selección ni iconos (todo va en assets/encantar/mejora/).

Hay que mapear (fijar con el mouse) 4 cosas, aparte del arma:
  upgrade   = la carta con la que se encanta (va en la casilla Upgrade del Laboratorio)
  protect   = Hyper Enchant Item Protect Card (OBLIGATORIA: sin ella un fallo destruye el arma)
  chance25 / chance15 = Enchant Chance +25 % / +15 % (opcionales; solo caben protector + UNA en Addition)

Uso (administrador, Laboratorio abierto):
  python scripts/mejorar.py --capturar weapon|upgrade|protect|chance25|chance15
  python scripts/mejorar.py --hasta 15 [--max N] [--suerte] [--probar]
Parada: clic derecho o botón lateral del mouse.
"""
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import encantar as E  # noqa: E402  (fija la ruta del proyecto y el DPI)

DIR = E.ROOT / "assets" / "encantar" / "mejora"
SELECTION = DIR / "seleccion.json"
CARDS = (("upgrade", "Carta de encantar (la de Upgrade)"), ("protect", "Protección (Item Protect)"),
         ("chance25", "Enchant Chance +25 % (opcional)"), ("chance15", "Enchant Chance +15 % (opcional)"))
CHANCE_ORDER = ("chance25", "chance15")          # si hay de las dos, se prefiere la mayor


def _norm(t: str) -> str:
    return re.sub(r"(\d+?)\s*0/0", r"\1%", t).lower()          # el OCR lee '15%' como '150/0'


def same(want: str, got: str) -> bool:
    """Mismo título de carta: letras parecidas Y los mismos números (+15 % no es +25 %)."""
    return E.same_card(want, got) and re.findall(r"\d+", _norm(want)) == re.findall(r"\d+", _norm(got))


class MejoraLab(E.Lab):
    def __init__(self, cfg: dict):
        super().__init__(cfg, SELECTION, DIR / "casillas.json", DIR)

    def verify(self, cards: list[str], level: int) -> None:
        """Antes de ✓: SU arma al nivel esperado, la carta de encantar en Upgrade y en Addition exactamente la protección
        (y la de probabilidad pedida). Siempre por tooltip, sin atajos: aquí un error puede destruir el arma."""
        lab, wrong = self.c["lab"], []
        if "protect" not in cards:
            wrong.append("la protección no está entre las cartas pedidas")
        w = self.read_at(tuple(lab["equipment"]))
        if w is None:
            wrong.append("no confirmo tu arma en Equipment")
        elif E.level_of(w) != level:
            wrong.append(f"el arma está en +{E.level_of(w)} y esperaba +{level}")
        up = self.slot_title(lab["upgrade"])
        if up is None or not same(self.titles["upgrade"], up):
            wrong.append(f"en Upgrade esperaba «{self.titles['upgrade']}» y hay {('«' + up + '»') if up else 'otra cosa o nada'}")
        pending = [self.titles[c] for c in cards if c != "upgrade"]
        found = [t for t in (self.slot_title(p) for p in lab["addition"]) if t is not None]
        print(f"  en el Laboratorio: Upgrade={up!r}, Addition={found}")
        for title in found:
            match = next((x for x in pending if same(x, title)), None)
            if match is None:
                wrong.append(f"en Addition hay algo que no pedí: {title or 'sin identificar'}")
            else:
                pending.remove(match)
        wrong += [f"falta en Addition: {x}" for x in pending]
        shot = self.snapshot("mejora_antes")
        if wrong:
            raise RuntimeError(f"NO pulso ✓ (podría destruirse): {'; '.join(wrong)}. Pulsa ✗ en el Laboratorio. (captura {shot})")

    def attempt(self, cards: list[str], level: int) -> dict | None:
        """Arma + cartas -> comprobar -> ✓ encanta -> leer resultado en Final -> ✓ devuelve el arma."""
        self._load(cards)
        self.verify(cards, level)
        if self.probe:
            raise RuntimeError("PRUEBA CORRECTA: está todo lo esperado y no pulsé ✓. Pulsa ✗ en el Laboratorio.")
        self.check()
        w = self.read_final()
        self.snapshot("mejora_despues")
        self.check()
        return w


def run(lab, target: int, max_n: int, suerte: bool) -> None:
    """Sube el arma hasta +target. Si falla y la protección la baja a +10, sigue intentando. La carta de probabilidad
    solo entra en el salto +14 -> +15. Se detiene ante cualquier cosa rara; nunca pulsa ✓ sin la protección comprobada."""
    lab.require_lab()
    level = E.level_of(lab.read())
    stuck = 0
    for i in range(1, max_n + 1):
        if level is None:
            print("No pude leer el nivel del arma; me detengo.")
            return
        if level >= target:
            print(f"¡Listo! El arma está en +{level}.")
            return
        if level < 10:
            print(f"El arma está en +{level} (esperaba +10 o más): algo raro, me detengo.")
            return
        for need in ("upgrade", "protect"):
            if need not in lab.titles or lab.find(need) is None:
                print(f"No veo la carta «{lab.titles.get(need, need)}» (¿se acabó? ¿no la fijaste?). No gasto nada.")
                return
        cards = ["upgrade", "protect"]
        if suerte and level == 14:
            chance = next((k for k in CHANCE_ORDER if k in lab.titles and lab.find(k) is not None), None)
            if chance:
                cards.append(chance)
            else:
                print("  sin cartas de Enchant Chance: sigo solo con la protección.")
        print(f"[{i}] +{level} -> +{level + 1} con {', '.join(lab.titles[c] for c in cards)}")
        w = lab.attempt(cards, level) or lab.read()
        new = E.level_of(w)
        if new is None:
            print("No encuentro el arma tras el intento (¿se destruyó? ¿quedó en el Laboratorio?). Me detengo: míralo tú.")
            return
        print(f"  resultado: +{new} ({'subió' if new > level else 'falló, bajó' if new < level else 'sin cambio'})")
        stuck = stuck + 1 if new == level else 0
        if stuck >= 3:
            print("El nivel no cambia tras 3 intentos: el Laboratorio no está aplicando. Detenido.")
            return
        level = new
    print(f"Fin de intentos: el arma está en +{level}.")


def main() -> None:
    cfg = E.load_config()
    if "--capturar" in sys.argv:
        kind, lab = E._arg("--capturar"), MejoraLab(cfg)
        for s in range(5, 0, -1):
            print(f"Pon el mouse sobre el objeto y no lo muevas… {s}")
            time.sleep(1)
        print("CAPTURA " + json.dumps({"kind": kind, "data": lab.capture_under_mouse(kind)}, ensure_ascii=False))
        return
    lab = MejoraLab(cfg)
    if not lab.weapon.get("uid"):
        raise SystemExit("Primero fija el arma (botón «Fijar arma»).")
    E.start_killswitch(["xbutton2", "rbutton"])
    lab.probe = "--probar" in sys.argv
    print(f"Arma fijada: {lab.weapon['base']}  UID {lab.weapon['uid']}")
    run(lab, int(E._arg("--hasta", 15)), int(E._arg("--max", 0)) or 10 ** 6, "--suerte" in sys.argv)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        print(e)

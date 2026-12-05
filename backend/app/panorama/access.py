"""What the street data says about a station for someone in a wheelchair. Silence means unknown."""

from __future__ import annotations

from .segments import Piece

SURFACES = {"asphalt": "асфальт", "paved": "твёрдое", "paving_stones": "плитка", "concrete": "бетон",
            "ground": "грунт", "unpaved": "без покрытия", "gravel": "гравий", "sand": "песок", "dirt": "грунт",
            "compacted": "укатанный грунт", "sett": "брусчатка", "cobblestone": "булыжник"}
KERBS = {"lowered": "понижен", "flush": "вровень", "raised": "поднят", "rolled": "скруглён", "no": "нет бордюра"}
YES_NO = {"yes": "да", "no": "нет", "limited": "ограниченно", "designated": "да"}
UNKNOWN = "нет данных"


def _join(values: list[str]) -> str:
    return ", ".join(dict.fromkeys(values)) if values else UNKNOWN


def facts(group: list[Piece]) -> list[dict]:
    def tagged(key, names):
        return [names.get(p.tags[key], p.tags[key]) for p in group if p.tags.get(key)]

    steps = any(p.tags.get("highway") == "steps" for p in group)
    kerbs = [KERBS.get(p.node_tags["kerb"], p.node_tags["kerb"]) for p in group if p.node_tags.get("kerb")]
    out = [("Лестница", "есть" if steps else "по данным OSM участок не лестница"),
           ("Покрытие", _join(tagged("surface", SURFACES))),
           ("Бордюр на переходе", _join(kerbs)),
           ("Ширина, м", _join([p.tags["width"] for p in group if p.tags.get("width")])),
           ("Уклон", _join([p.tags["incline"] for p in group if p.tags.get("incline")])),
           ("Отметка wheelchair", _join(tagged("wheelchair", YES_NO)))]
    if steps:
        out.insert(1, ("Пандус у лестницы", _join(tagged("ramp:wheelchair", YES_NO) or tagged("ramp", YES_NO))))
    return [{"label": label, "value": value, "known": value != UNKNOWN} for label, value in out]

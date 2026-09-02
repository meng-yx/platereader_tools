"""The example map behind the app's "Load example" button.

Kept out of app.py so the editor starts on an empty plate and nothing here can
leak into a real map by accident.
"""

from __future__ import annotations

from typing import Any, Dict

from . import model


def example_state() -> Dict[str, Any]:
    """A 96-well plate: carbon sources, an antibiotic titration, and a treatment.

    The antibiotic layer is written as *formulas* - each well is half the one to
    its left - so the example also shows what a serial dilution looks like once
    it round-trips through the workbook. Edit column 1 and the row follows.
    """
    state = model.new_state(96)
    state["components"] = [
        {"group": "Carbon source", "name": "Glucose", "unit": "g/L",
         "stock": 400.0, "stock_unit": "g/L", "hue": 0},
        {"group": "Carbon source", "name": "Glycerol", "unit": "g/L",
         "stock": 500.0, "stock_unit": "g/L", "hue": 1},
        {"group": "Antibiotic", "name": "Kanamycin", "unit": "ug/mL",
         "stock": 50.0, "stock_unit": "mg/mL", "hue": 2},
        {"group": "Antibiotic", "name": "Ampicillin", "unit": "ug/mL",
         "stock": 100.0, "stock_unit": "mg/mL", "hue": 3},
    ]
    model.sync_layers(state)

    carbon = state["layers"]["Carbon source"]
    for r in range(8):
        name = "Glucose" if r < 4 else "Glycerol"
        for c in range(12):
            carbon["comp"][r][c] = name
            carbon["conc"][r][c] = round(2.0 * (c + 1), 2)

    antibiotic = state["layers"]["Antibiotic"]
    for r in range(8):
        for name, first_col, top in (("Kanamycin", 0, 100.0), ("Ampicillin", 6, 200.0)):
            for step in range(6):
                c = first_col + step
                antibiotic["comp"][r][c] = name
                antibiotic["conc"][r][c] = top / (2 ** step)
                if step:                       # "half the well to my left"
                    antibiotic["formula"][r][c] = f"={model.ROW_LABELS[r]}{c}/2"
    # a plate-wide treatment layer: nothing to do with either component group
    for r in range(8):
        for c in range(12):
            state["treatment"][r][c] = "aerobic" if r < 4 else "anaerobic"
    return model.sync_treatments(state)

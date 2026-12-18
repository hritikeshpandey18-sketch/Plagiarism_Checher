"""Generate the demo files.

    python samples/make_samples.py

essay.docx / essay.pdf        an essay with copied, reworded and disguised passages
submissions/                  five short answers to one assignment, two of them shared
images/originals/             four pictures (stand-ins for photos found online)
images/suspect/               edited copies of them, plus one genuinely different picture
report_with_figures.docx      a report whose text is original but which reuses a figure
code/                         four solutions to one programming task (hand-written, kept as is)
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from docgen import make_docx, make_pdf  # noqa: E402
from essay_text import ESSAY  # noqa: E402
from imggen import collage, edits, encode, scene  # noqa: E402

QUESTION = ("Assignment 3. In no more than 200 words, explain why the water cycle matters for "
            "agriculture and describe one way farmers can use water more efficiently.")

ANSWERS = {
    "student_01_aarav.txt": "Farming depends on rain arriving at the right time. Evaporation from "
    "oceans forms clouds that later fall as rain on fields, refilling rivers and the ground water "
    "that wells draw on. When the cycle is disturbed by drought, harvests fail. One efficient "
    "method is drip irrigation, which delivers small amounts of water straight to the roots "
    "through pipes with tiny holes, so far less is lost to evaporation and runoff than with "
    "flooding a field.",
    "student_02_bea.txt": "Without the water cycle there would be no fresh water for crops. The "
    "sun heats lakes and seas, vapour rises and condenses, and precipitation returns water to the "
    "land. Farmers can save water by collecting rain from roofs in tanks during the wet season "
    "and using it when the dry months arrive, which also protects them during short droughts.",
    "student_03_chen.txt": "Farming depends on rain arriving at the right time. Evaporation from "
    "oceans forms clouds that later fall as rain on fields, refilling rivers and the groundwater "
    "that wells draw from. When this cycle is disturbed by a drought, harvests can fail. A good "
    "method is drip irrigation, which delivers small amounts of water straight to plant roots "
    "through pipes with small holes, so much less is lost to evaporation and runoff.",
    "student_04_dina.txt": "Crops need a steady supply of water, and nearly all of it comes from "
    "the water cycle: evaporation, condensation into clouds, and rainfall. Mulching is a simple "
    "way to save water, because a layer of straw or leaves over the soil keeps it moist and "
    "shaded, slowing evaporation and keeping weeds down.",
    "student_05_eli.txt": "Agriculture uses about seventy percent of the fresh water people "
    "take from rivers and aquifers, and all of that water is part of the water cycle. Scheduling "
    "irrigation with soil moisture sensors means farmers only water when the ground is actually "
    "dry, instead of on a fixed timetable, which can cut water use substantially.",
}


REPORT = """Field report: the courtyard garden

Over the spring term our group surveyed the courtyard garden behind the science block. We counted
the plants in each bed, measured soil moisture once a week and photographed the beds from the
same corner every Friday so that changes would be easy to compare.

The east beds stayed wetter than the west beds throughout, probably because the building shades
them after midday. Bees were most common on the lavender and the borage. The figures below show
the garden at the start of the survey and one of the reference pictures we used."""


def make_images() -> None:
    orig_dir = HERE / "images" / "originals"
    sus_dir = HERE / "images" / "suspect"
    orig_dir.mkdir(parents=True, exist_ok=True)
    sus_dir.mkdir(parents=True, exist_ok=True)
    names = {11: "lakeside.jpg", 12: "hill_town.jpg", 13: "market.png", 14: "harbour.jpg"}
    pics = {}
    for seed, name in names.items():
        pics[seed] = scene(seed)
        fmt = "PNG" if name.endswith(".png") else "JPEG"
        (orig_dir / name).write_bytes(encode(pics[seed], fmt, **({"quality": 92} if fmt == "JPEG" else {})))
    e11, e12, e13 = edits(pics[11]), edits(pics[12]), edits(pics[13])
    (sus_dir / "my_photo_small.jpg").write_bytes(encode(e11["resized_jpeg"], "JPEG", quality=55))
    (sus_dir / "mirrored_view.png").write_bytes(encode(e12["mirrored"]))
    (sus_dir / "detail_crop.jpg").write_bytes(encode(e13["cropped"], "JPEG", quality=85))
    (sus_dir / "tilted.jpg").write_bytes(encode(e11["rotated15"], "JPEG", quality=85))
    (sus_dir / "poster.jpg").write_bytes(encode(collage(pics[14], 77), "JPEG", quality=88))
    (sus_dir / "grey_version.png").write_bytes(encode(e12["grayscale"]))
    (sus_dir / "my_own_picture.jpg").write_bytes(encode(scene(42), "JPEG", quality=90))
    make_docx(HERE / "report_with_figures.docx", REPORT,
              [encode(scene(50), "JPEG", quality=88),
               encode(e13["brighter"].resize((640, 480)), "JPEG", quality=85)])


def main() -> None:
    make_images()
    make_docx(HERE / "essay.docx", ESSAY)
    make_pdf(HERE / "essay.pdf", ESSAY)
    sub = HERE / "submissions"
    sub.mkdir(exist_ok=True)
    (HERE / "assignment_question.txt").write_text(QUESTION + "\n", encoding="utf-8")
    for name, answer in ANSWERS.items():
        (sub / name).write_text(f"{QUESTION}\n\n{answer}\n", encoding="utf-8")
    print(f"Wrote essay.docx, essay.pdf, assignment_question.txt, {len(ANSWERS)} submissions, "
          f"images/ and report_with_figures.docx to {HERE}")


if __name__ == "__main__":
    main()

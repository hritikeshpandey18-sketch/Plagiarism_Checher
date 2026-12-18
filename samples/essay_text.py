"""Text of the demo essay. Built here so the test-suite and the sample generator share it.

What it contains, paragraph by paragraph:
1. Original writing.
2. A sentence copied word for word from urban_heat_islands.txt.
3. A passage copied from the same source with a few words changed (near-verbatim).
4. A lightly reworded passage from green_roofs.txt (paraphrase).
5. A properly quoted and cited sentence (excluded from the score by default).
6. A copied sentence disguised with look-alike Cyrillic letters and zero-width spaces.
7. Original writing, then a References section (excluded by default).
"""

ZWSP = "​"

ESSAY = f"""Keeping Our Cities Cool

When I walked home from the library last July, the pavement outside my building was still warm at ten o'clock at night, long after the sun had set. That experience made me curious about why cities seem to hold on to heat, and what planners can do about it.

The main cause is the replacement of vegetation and moist soil with materials such as asphalt, concrete and brick. These surfaces absorb a large share of incoming sunlight and store it as heat.

Human activity also adds more heat. Air conditioners, cars and factories all release waste heat directly into the street. On a hot summer day, the energy released by air conditioning alone can raise the local air temperature by a noticeable amount, which in turn increases the demand for cooling.

One promising solution is the green roof. Plants and soil absorbed rainwater and released it slowly, which reduces pressure on the drainage system during heavy storms. These roofs also insulate buildings beneath them, which lowers heating cost in winter and cooling cost in summer.

As one report puts it, "the best results come from combining these measures rather than relying on any single solution" (Smith, 2021).

Higher temperatures incr{ZWSP}ease the risk of heat strоke and dehydr{ZWSP}ation, particulаrly among elderly people and those who work outdoors.

In my own neighbourhood, the city council could start by planting trees along the main road and painting the roof of the bus depot white. Both ideas are cheap, quick and visible, which matters when budgets are tight and residents want to see results.

References
Smith, J. (2021). Cooling the City. Urban Press.
"""

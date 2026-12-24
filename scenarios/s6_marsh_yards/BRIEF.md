# Brief for Rhino's AI (or any agent): Marsh Yards yield study

Open `before.3dm`, run `RedlineStart`, then paste this into the AI panel:

> You are working on the Marsh Yards master plan open in this model. Buildings are extrusions on layer
> UD::09_Buildings; parks are on UD::05_OpenSpace. The investor wants about 15% more housing without buying land. Add
> residential floor area: make the towers taller, add new residential buildings where there is room (the Common is
> large), and go taller on the low buildings along Alder Street. Work directly in the model.

Then run `Redline`. Every change is checked against `urban/presets/us_phased_master_plan.json`. The brief leaves the
limits out on purpose: that is how such briefs usually arrive.

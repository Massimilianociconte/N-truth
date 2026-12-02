# Silver annotation guidelines: Methods passages (v1.5)

Operational guidelines for the teacher annotations of the silver set
(`packages/ntruth/training/silver_methods.py`). The set is used only for training the fast extractor
(E19). It is never gold, never a test for N-Truth claims, and not the real
anchor.

Every example below is invented for these guidelines. None of them is copied
from an article.

v1.1 adds the conventions that a 13-passage pilot showed to be ambiguous:
- restated counts;
- value lists;
- labels with digits;
- the entity and property of a quantity;
- which containers count for `nested_in`.

v1.2 settles what two pilot batches (50 passages, double annotation) left open:
- a unit form that also occurs inside a non-unit phrase or a format modifier;
- replicate counts of cultured cells that are not said to be primary;
- the edges of a quantity: variable names, comparators, "per X", repeated
  units, clock times, repetitions;
- which link words make a relation explicit.

The first silver set (v2026-09-27) was annotated under v1.2. The pilot batches
were redone.

v1.3 adds what the quality review of the first set (1,250 passages) showed to be
ambiguous or inconsistent, and one new field:
- the head-noun rule for units: modifiers, two-noun names, organism words before
  a unit, cell-line names followed by "cells" (section 3.1);
- inventory gaps: clutches, housing tanks, culture vessels, non-animal organisms
  (section 3.2);
- the lifecycle **stage** of every count (section 4.1);
- the relation conventions of the review: slash, link words, pups in litters,
  suppliers, "cut into", chains of "per" (section 5.1);
- no entity for the parameters of a step (section 6).

Part of v1.3 is enforced by code on the final annotations
(`silver_methods.normalize_final`, `reconcile.py --normalize`). Annotators apply
all of it anyway. The first set gets the code rules and a separate stage
annotation of its counts. New sets are annotated under v1.3 from the start.

v1.4 settles what the annotators of the targeted set (636 passages) flagged as
open, and replaces one skip rule:
- a count whose unit the passage does not state is annotated with unit `""`
  instead of skipping the whole counts task (section 4);
- link words for relations: "to a cage", "consisting of", "containing",
  "belonging to", trailing "each", "converted into", "excised from"; data are
  not material; instruments are never containers (section 5);
- the edges and fields of a quantity: "between", "exactly", the unit is what
  follows the number, no leading hyphen, "old" in ages, no entity for `n = 6`
  (section 6);
- possessives, datasets, laboratory-prepared material (section 3);
- three stage rules: "included in each group", routine husbandry, "used for"
  an intervention (section 4.1).

The mechanical parts of v1.4 are enforced by code on both sets (possessives,
`n = 6`, "between", unit after the number, hyphen, "old"). The other changes are
applied to the existing sets by targeted double review.

v1.5 settles what the annotators and adjudicators of the third targeted set
(393 passages) found open and mostly resolved the same way:
- sequencing lanes and flow cells are parts of the instrument: not units, not
  containers and not counts; their numbers are quantities only (sections 3
  and 4);
- "colonies" is Object only for colonies of cultured cells that are counted
  or scored; colonies of a microbial isolate are not units (section 3);
- a descriptive noun next to a named cell line ("normal human astrocytes
  (NHA)", "the MG-63 cell line") is not a separate unit: the name is the
  mention (section 3.1);
- verbs that turn one material into another ("reverse transcribed into",
  "fragmented into", "digested into", "dissociated into", "differentiated
  into") give `derived_from`, like "converted into" (section 5);
- "or more", "or fewer" and "or less" after a number are comparators: part of
  the quantity, not of the unit (section 6).

The comparator rule is enforced by code (`silver-normalize/1.5`). The other
changes are applied to all three sets by targeted double review.

## 1. Principles

1. **Passage only.** Annotate what this passage states. Do not use the rest of
   the article, domain knowledge or what is "usually" done.
2. **Copy, never paraphrase.** Every mention, quote, quantity, unit, entity and
   property is copied character for character from the passage, with the same
   symbols (µ, °, ×, −, ±). Do not fix typos or spacing.
3. **Complete within a task.** When you annotate a task, list everything the task
   asks for in the passage. A missing item teaches the model to miss it.
4. **Skip, do not guess.** If you cannot annotate a task confidently and
   completely, put the task in `skip` with a short reason. A skipped task is
   left out of training. It does not become an empty answer. **v1.4:** a count
   whose unit the passage does not state is not a reason to skip: annotate it
   with unit `""` (section 4). Skip counts only when a number itself or what it
   refers to cannot be read.
5. **Consistency beats taste.** Follow the conventions below even when another
   choice looks reasonable. Two annotators work independently and are compared.

## 2. Output

One JSON object per passage, one line per object in the output file:

```json
{"passage_id": "...", "units": [...], "counts": [...], "relations": [...],
 "quantities": [...], "skip": {}}
```

Under v1.3 every count also has a `stage` key (section 4.1).

`skip` maps a task name (`units`, `counts`, `relations`, `quantities`) to a
reason, for example `{"counts": "unit of n = 6 not stated"}`. When there is
nothing to annotate, the value is an empty list `[]`, not a skip.

## 3. Units

**What:** the experimental and sampling units of the study that the passage
mentions: the things that are counted, allocated, treated, contained, sampled or
measured. The type must come from the inventory below.

**Format:** a list of **distinct** surface forms with their type:
`[["mice", "Animal"], ["cages", "Cage"]]`. List each surface form once. The code
finds every occurrence in the passage (case-insensitive, whole words, longest
form first) and writes them out in text order. Do not repeat a mention for each
occurrence. So list only forms that denote a unit **everywhere** they appear in
the passage.

A form may also occur inside a longer phrase where it is not a unit, such as
"plate" in "plate reader", "tumor" in "tumor group", or "well" in the format
modifier "96 well plates" (the hyphenated "96-well" is never matched). Then add
those phrases,
copied, as a third element: `["plate", "Plate", ["plate reader"]]`. Occurrences
inside them are not written out. If the form has another meaning that no phrase
can isolate, skip `units`.

**Span:** the head noun as written, plural or singular, plus a preceding noun
when the two form the unit name ("tissue sections", "brain slices",
"fields of view", "regions of interest").

Leave out:
- numbers and determiners;
- adjectives of sex, age, strain, genotype or treatment ("male", "C57BL/6J",
  "wild-type", "treated");
- format modifiers such as "96-well".

So "twelve male C57BL/6J mice" gives `mice` and "96-well plates" gives
`plates`. For named cell lines the mention is the name only: `HeLa`,
`HEK293T`, `SH-SY5Y`.

| Type | Use for (as units of this study) |
|---|---|
| Animal | mice, rats, animals, pups, offspring, embryos, larvae, fish, flies, worms and other individual animals |
| Dam | dams, mothers (animal) |
| Litter | litters |
| Cage | cages |
| Cohort | cohorts |
| HumanDonor | patients, participants, donors, subjects, volunteers, individuals (humans) |
| PrimarySample | collected samples: biopsies, specimens, samples, blood/serum/plasma/CSF samples, swabs |
| Tissue | organs and tissues collected or analysed: brains, livers, tumours, retinas |
| Section_ | tissue sections, slices, cryosections |
| Explant | explants |
| CellLine | named cell lines, or "cell line(s)" |
| CellCulture | cultures of cell lines ("cultures", "cell cultures") |
| PrimaryCulture | "primary cultures" |
| Organoid | organoids, spheroids |
| Cell | cells and cell types as units ("cells", "neurons", "macrophages", "hepatocytes") |
| Plate | plates, dishes, flasks |
| Well | wells |
| Field | fields, fields of view |
| Image | images, micrographs, stacks |
| ROI | ROIs, regions of interest |
| Object | segmented objects: nuclei, puncta, spines; colonies of cultured cells that are counted or scored (v1.5), not colonies of a microbial isolate |
| Aliquot | aliquots |
| Pool | pools |
| Batch | batches |
| Library | libraries (sequencing) |
| Run | runs (sequencing or acquisition) |
| Passage | cell-culture passages |
| Thaw | thaws |

Do not annotate:
- groups, conditions, genotypes, treatments, time points, replicates;
- reagents, antibodies ("mouse anti-GFP": `mouse` is not a unit);
- instruments, including chambers and holders that belong to an instrument
  (an Ussing chamber, a recording chamber, a flow cell), and sequencing lanes
  (v1.5);
- coverslips and slides (not in the inventory);
- units mentioned only as a generic statement not about this study;
- datasets, data sets, recordings and data files, whether downloaded or
  acquired in the study (v1.4); their images stay Image;
- material prepared in the laboratory and called "samples": fractions,
  extracts, lysates, supernatants, dilutions, reaction mixes (v1.4).
  PrimarySample is only for material collected from an organism, a donor, a site
  or the environment.

### 3.1 The head noun decides (v1.3)

A unit mention is the **head** of its noun phrase. A unit word used to modify
another noun is not a unit there.

- **Modifier of a non-unit noun.** "cell viability", "cell counts", "tumor
  volume", "litter size", "animal group", "animal experiments", "mouse line",
  "plate reader", "library preparation", "section thickness": no unit. Add the
  phrase as an excluded phrase (third element) or drop the form if it never
  denotes a unit.
- **Two nouns that name one unit.** "tissue sections", "brain slices", "blood
  samples", "serum samples", "neuron nuclei", "retina explants", "tumor cells":
  one form, with the type of the head (`tissue sections` is Section_,
  `tumor cells` is Cell). Do not list the modifier separately for that
  occurrence.
- **Organism word before a unit.** "mouse brains", "rat pups", "male mice",
  "donor leukocytes", "patient samples": the organism word is a modifier and is
  not listed there (`brains`, `pups`, `mice`, `leukocytes`, `samples`). It
  stays a unit where it heads its own phrase ("brains were taken from the
  mice"). "male"/"female" are units only as nouns ("one male and two females
  per cage", "Males (n = 44)").
- **Named cell line + "cells".** "HeLa cells", "SH-SY5Y cells": the name is the
  CellLine mention; the following "cells" is not a separate Cell mention.
- **Descriptive noun with a named line (v1.5).** "normal human astrocytes
  (NHA)", "neural stem cells (NSC-CB660)", "the MG-63 cell line", "THP-1
  monocyte-like cells": the name is the only unit mention for those cells; the
  descriptive noun and "cell line" are not listed there.
- **Format modifiers.** "96 well plates", "24-well plates": only `plates`.
- **Possessives (v1.4).** "the dams' weight", "each animal's cage", "the
  patients' records": the possessor modifies the following noun and is not a
  unit there. It stays a unit where it heads its own phrase.
- **Non-unit phrases that contain a unit form** must be excluded: names of
  reagents, kits, guidelines, committees, facilities, suppliers ("Guide for the
  Care and Use of Laboratory Animals", "Zebrafish Core Facility"), line names
  ("zebrafish transgenic lines"), processes ("cell culture medium").
- The same form in two cases ("Pups" and "pups") is one form: the code matches
  forms case-insensitively.

### 3.2 Inventory gaps (v1.3)

| Seen in passages | Type |
|---|---|
| clutches (zebrafish, frogs) | Litter |
| tanks, aquaria, pens that house animals | Cage |
| culture vessels holding cultures or explants: flasks, bottles, jars, vessels, chambers, chamber slides | Plate |
| non-animal organisms counted as individuals: plants, seedlings, single microbial isolates | none: do not list; their counts get unit `""` (v1.4) |
| datasets, records, images downloaded from a database | none |

Microbial cultures stay CellCulture (section 4). Coverslips and slides stay
outside the inventory but are containers for `nested_in`.

## 4. Counts

**What:** every statement of **how many** units, samples or observations the
study has, in text order. Each number is its own count. For example,
"24 males and 24 females" gives two counts.

A count restated at once in parentheses is **one** count, and its quote spans
both parts: "two rats (n = 2)". The same number stated again in another
sentence is a new count.

**Fields:**
- `quote`: the minimal contiguous span that states the count, copied. It must
  contain the number as written and, when adjacent, the counted noun. Examples:
  `n = 8 mice per group`, `three independent experiments`, `in triplicate`,
  `four per cage`, `a total of 36 patients`.
- `n`: the number as an integer. Number words become digits (`three` gives 3,
  `triplicate` gives 3). For EXACT, APPROXIMATE, LOWER_BOUND and UPPER_BOUND it
  is set. For RANGE and NOT_REPORTED it is `null`.
- `low`, `high`: only for RANGE (for example, `3-5 mice`, `between 6 and 8
  wells`); otherwise `null`.
- `quantifier`:
  - `EXACT`: a plain number, `n = 8`;
  - `APPROXIMATE`: `approximately`, `about`, `~`;
  - `RANGE`: a range;
  - `LOWER_BOUND`: `at least`, `≥`, `more than`, `>`;
  - `UPPER_BOUND`: `up to`, `at most`, `≤`, `<`;
  - `NOT_REPORTED`: only when the passage says explicitly that the number is
    not reported or unknown.
- `unit`: the inventory type of what is counted. Rules for the frequent cases:
  - **Explicit noun.** Use the type of the noun (`8 mice` gives Animal,
    `5 fields` gives Field).
  - **Bare n.** For "n = 6 per group", use the unit the passage allocates to
    groups ("mice were randomly assigned ... n = 6 per group" gives Animal).
    If the passage does not say what n counts, the unit is `""` (v1.4).
  - **Independent experiments or biological replicates.** The type is the
    material that is replicated, as stated in the passage:
    - cell-line cultures, and cultured cells or microbial cultures not said to
      be primary, give CellCulture;
    - primary cells give PrimaryCulture;
    - organoids give Organoid;
    - animals give Animal;
    - donors give HumanDonor;
    - patient samples give PrimarySample.

    If the passage does not state what is replicated, the unit is `""` (v1.4).
    A replicate that is a group of organisms outside the inventory ("each
    replicate was a group of 200 larvae") also gets `""`.
  - **Technical replicates or triplicate measurements.** Wells in a plate
    assay (including qPCR and ELISA, also when the wells are not named) give
    Well. Repeated measurements of the same aliquot or sample, in tubes or in an
    instrument, give Aliquot. If the passage does not say which, the unit is
    `""` (v1.4).
  - **Outside the inventory (v1.4).** Counts of things the passage counts as
    units but the inventory has no type for (plants, lesions, defects, colonies
    of a microbial isolate) get unit `""`.
  - **Unit `""` (v1.4)** keeps the number, the quantifier and the stage. It is
    an abstention on the type, not a guess: never use it when the passage does
    state the unit.
  - **Humans.** Participants, patients and volunteers give HumanDonor.

Not counts:
- seeding densities and cell numbers used as material amounts
  (`2 × 10^4 cells/well`, `1 × 10^6 cells were lysed`), which are quantities;
- doses, concentrations, ages (`8-week-old`), durations;
- repetitions of a procedural step (`washed three times`);
- numbers of groups, doses, time points, genotypes or conditions (`four groups`);
- allocation ratios (`1:1`);
- statistical test names;
- sequencing lanes and flow cells (v1.5): parts of the instrument, whose
  numbers are quantities only ("sequenced on two lanes"). The material
  sequenced (libraries, samples) is counted as usual.

Counts of cells, fields, images or objects **analysed or scored** are counts
(`at least 100 cells per condition` gives LOWER_BOUND 100 Cell).

Also not counts (v1.4): a mean or median written with a spread or with decimals
("53.8 ± 3.6 nuclei per mouse", "an average of 12.4 cells per field") is a
measurement, not a count. A whole number introduced by "an average of" or "a
median of" ("an average of 9 fields of view per animal") is an APPROXIMATE count.

Also not counts (v1.3): a number that only defines the composition of a pool
or sample ("10 larvae per sample" is a count of larvae, but "one sample" in "one
sample of 10 larvae" is not a count of samples); the number of cells injected or
seeded as material (`5 × 10^6 cells per mouse`).

### 4.1 Stage (v1.3)

Every count has a `stage`: the step of the study's lifecycle that the passage
states for **those** units. It is one of:

| stage | Use when the passage says that the counted units... | Invented examples |
|---|---|---|
| `planned` | were planned or calculated before the experiment | "a sample size of 10 per group was calculated", "power analysis indicated n = 8", "we aimed to include 30 patients" |
| `allocated` | were assigned, randomized or divided into groups (group sizes at allocation) | "mice were randomly assigned to three groups (n = 10 per group)", "rats were divided into two groups of 8" |
| `treated` | received a treatment, exposure or procedure | "12 mice received LPS", "eight rats underwent surgery", "cells from 3 donors were stimulated" |
| `observed` | were measured, tested, imaged, recorded or sampled, or completed or survived the study | "brains from 5 mice were imaged", "20 neurons were recorded", "seven animals completed the protocol" |
| `excluded` | were excluded, removed, lost, died or did not meet a criterion | "two mice died during surgery", "3 samples were excluded as outliers" |
| `analyzed` | entered an analysis, or are what the n of a statistical statement counts | "data from 6 mice per group were analysed", "n = 4 independent experiments", "n represents the number of animals" |
| `""` | the passage gives no lifecycle cue | "24 male Wistar rats were used", "housed four per cage", "in triplicate", "a total of 36 patients" |

Rules:
- Decide from the verb or the phrase that governs the count, in this passage.
  "Mice (n = 10 per group) were treated with X" is `treated`; "were randomly
  assigned to receive vehicle or X (n = 8 per group)" is `allocated`.
- Statistical statements ("n = 5 per group", "from three independent
  experiments") in a sentence about data, analysis, results, figures or
  statistics are `analyzed`. Replicate counts in a sentence about how an assay
  was run ("in triplicate", "performed in three independent experiments") are
  `""` unless the sentence ties them to the analysis.
- Housing densities, litter sizes and composition counts ("four per cage",
  "8 pups per litter", "housed in pairs", "pairs of females") are `""`.
- When two cues compete and neither governs the count, use `""`. Do not guess:
  `""` is a valid answer, not a skip.
- **One count, two verbs.** When the counted units are the subject or object of
  coordinated verbs ("were collected and analysed", "were randomized and
  treated"), use the latest stage stated, in the order planned, allocated,
  treated, observed, analyzed. `excluded` wins over every other stage.
- **Euthanasia.** Units euthanized, sacrificed or killed to collect samples or at
  the end of the study are `observed`. Units euthanized early (humane endpoint,
  illness, injury) are `excluded`.
- **Enrolment.** Recruited, enrolled or "included in the study" is `""`: the
  lifecycle has no enrolment stage. "Included in the analysis" is `analyzed`.
- **Replicates.** The verb decides: "each sample was measured in triplicate" is
  `observed`; "experiments were performed in triplicate" or "repeated three
  times" is `""`.
- **"Analysed" means two things.** A laboratory or imaging measurement of each
  unit ("samples were analysed by LC-MS", "sections were analysed under the
  microscope", "analysed in duplicate") is `observed`. `analyzed` is only for
  data entering a statistical analysis or the n of a statistical statement
  ("data from 6 mice per group were analysed", "n = 5 per group", "included in
  the analysis").
- **Treatment is the intervention of the design.** `treated` is for the
  experimental intervention applied to the units: drug, vehicle, diet,
  exposure, surgery, injection, infection, transfection, stimulation, behavioural
  manipulation. Laboratory processing of samples for measurement (fixing,
  staining, sectioning, lysis, library preparation, sequencing) is `observed`
  for the units measured. Terminal perfusion to collect tissue is `observed`
  (as euthanasia).
- **Sampling.** Units from which material is collected, isolated or cut ("cells
  isolated from 8 donors", "biopsies from 12 patients") are `observed`.
- **Group sizes (v1.4).** "Eight animals were included in each group" and "n =
  8 per group" in a sentence that forms the groups are `allocated`.
  "Included in the study" stays `""`.
- **Routine husbandry is not a treatment (v1.4).** Vaccination, deworming,
  acclimatization, quarantine and standard diet of all animals, when they are not
  the intervention being compared, are `""`.
- **"Used for" an intervention (v1.4).** "Six mice per group were used for the
  LPS challenge" is `treated`; "used for imaging" is `observed`.

## 5. Relations

Two types, only when the passage states them. List each distinct triple once,
in order of first mention.

- `nested_in` is `["nested_in", contained, container]`. A unit sits inside a
  larger unit and is not produced from it. Examples:
  - animals in cages ("housed four per cage" with "mice" gives
    `["nested_in", "mice", "cage"]`);
  - pups in litters;
  - cells in wells or plates ("cells were seeded in 24-well plates" gives
    `["nested_in", "cells", "plates"]`);
  - wells in plates;
  - fields or ROIs within sections or images.
- `derived_from` is `["derived_from", derived, origin]`. A material or sample
  is obtained from another one. Examples:
  - tissue from animals ("brains were collected from the mice" gives
    `["derived_from", "brains", "mice"]`);
  - cells isolated from tissue or blood;
  - RNA or lysate from cells;
  - sections cut from tissue;
  - libraries prepared from RNA;
  - organoids generated from biopsies.

Mentions follow the unit span rule: head noun without numbers, determiners or
modifiers. They may be any noun, not only inventory types ("blood", "RNA",
"supernatant"). Both must appear in the passage.

For `nested_in` the contained item is a unit (animals, cells, wells, fields...).
The container is a unit or a physical holder:
- cage, litter, cohort;
- well, plate, dish, flask;
- coverslip, slide, beaker, tank;
- section, image.

Not containers, and not annotated:
- groupings such as group, replicate, treatment or condition;
- material put into a container ("200 µL of sample was added to each well").
  That is a placement, not a nesting.

When a sentence names both a general and a specific unit next to the container
("rats were housed with one male and two females per cage"), link the nouns
that the container phrase counts: `male` and `females` to `cage`.

Explicit means that the sentence itself links the two mentions:
- containment: in, into, onto, per, within, of (each), "housed with", "seeded
  in", "wells of a plate"; v1.4 adds "to a" or "to each" with a container
  ("four mice to a cage"), "consisting of", "composed of", "containing" and
  "comprising" between two units ("pools consisting of 10 mosquitoes", "cages
  containing four rats"; not "buffer containing 1% BSA", which is not a unit),
  "belonging to" ("pups belonging to five litters"), a trailing "each"
  that refers to a unit named in the same clause ("three sections, 40 cells
  each"), "for each" or "in each" before a unit, which work like "per"
  ("five fields of view for each sample"), and units "assigned",
  "allocated", "distributed", "transferred" or "introduced" to or into a
  container they then stay in ("bees were assigned to cages", "flies were
  transferred to fresh vials");
- origin: from, of ("metastases of KPC mice"), isolated / obtained / collected
  / harvested / extracted / prepared / cut / generated / established / derived
  from, "used to generate"; v1.4 adds "converted into" (the product derives
  from the source), and v1.5 the other verbs that turn one material into
  another: "reverse transcribed into", "fragmented into", "digested into",
  "dissociated into", "differentiated into" ("RNA was reverse transcribed into
  cDNA" gives `["derived_from", "cDNA", "RNA"]`; "iPSCs were differentiated
  into neurons" gives `["derived_from", "neurons", "iPSCs"]`); "excised from", "dissected from", "removed from",
  "separated from" and "out of", when material or tissue is taken from an
  organism, a tissue or another material ("brains were removed from the
  skull"). Organisms or eggs taken out of a container or holding unit
  ("pupae removed from brood frames", "larvae taken out of the tank") are
  `nested_in` that container, like pups taken from a litter.

A relation implied only by domain knowledge is not annotated. When the
attachment of the link is ambiguous (two candidate mentions), skip
`relations`.

### 5.1 Conventions (v1.3)

1. **Slash = per.** "cells/well", "mice/cage" state containment:
   `["nested_in", "cells", "well"]`. A slash between two plurals or two units of
   the same kind is a list ("males/females", "images/neurons"), not containment.
2. **Link words are only those above.** "on" or "mounted with" alone are not
   enough ("seeded on coverslips" is not explicit).
3. **"per" always states containment**, also for material derived from the
   container: "five sections per animal" gives `["nested_in", "sections",
   "animal"]`; "10 images per well" gives `["nested_in", "images", "well"]`.
4. **Chains of "per" attach to the first head.** "three images per animal per
   region" gives images in animal and images in region, not animal in region.
5. **Pups taken from a litter** are `["nested_in", "pups", "litter"]`.
   Offspring born to dams stay `derived_from` (offspring from dams).
6. **Suppliers are never origins.** Companies, vendors, biobanks, repositories,
   animal facilities and institutions are not `derived_from` targets.
7. **Cutting and splitting make new material.** "tissue was cut into sections",
   "samples were split into aliquots", "divided into halves" give
   `["derived_from", "sections", "tissue"]`, `["derived_from", "aliquots",
   "samples"]`.
8. **Placement is not nesting.** "20 mg of liver per well", "cells (5 × 10^6
   per mouse) were injected": material put into a container or animal is not
   a `nested_in` of the material.
9. Groups, conditions, treatments, genotypes, time points and replicates are
   never mentions of a relation.
10. **Data are not material (v1.4).** Images, spectra, recordings or data
    "acquired from" or "recorded from" samples are not `derived_from` them.
    Only material derives from material.
11. **Instruments are never containers (v1.4)**, even when a tissue is mounted
    in them (an Ussing chamber, a recording chamber).

## 6. Quantities

**What:** every numeric value in the passage that expresses a measure, amount
or count, in text order, one item per occurrence. This includes:
- volumes, masses, concentrations, doses;
- durations, time points ("day 3", "24 h"), ages;
- temperatures, speeds (`3000 × g`, `200 rpm`), wavelengths;
- magnifications (`10×`), dilutions (`1:1000`), percentages;
- counts of things (`8 mice`);
- statistical thresholds (`P < 0.05`).

A quantity must contain a numeral, in digits or as a number word (`three`).
Words such as "twice" or "triplicate" are not quantities, even though
"triplicate" can be a count. Repetitions with a numeral are quantities
(`three times`, `45 cycles`).

**Lists and ranges.** A list or range of values that shares **one** written unit
is one quantity: `0.6, 1.2 or 2.0 mg`, `days 1, 7 and 14`,
`3000 to 4000 mg/day`. When the unit is written on each value, each value is its
own quantity: "18°C–22°C" gives `18°C` and `22°C`.

**Edges of the span:**
- A variable name before the value is not part of the quantity. It goes in
  `property`: "pH 7.4" gives quantity `7.4` with property `pH`; "MOI = 1" gives
  `1` with property `MOI`. The only exception is the count notation `n = 6`,
  which stays whole.
- A comparator or qualifier attached to the value is part of it: <, >, ≤, ≥,
  ~, ±, about, approximately, around, exactly, at least, at most, up to, more
  than, less than, within (`within 15 min`, `at least 3 h`).
- **"between" is not part of a range (v1.4).** "between 6 and 8 weeks" gives
  `6 and 8 weeks`.
- **"or more" is a comparator (v1.5).** "or more", "or fewer" and "or less"
  after the number are part of the quantity but not of the unit: "three or
  more nuclei" gives quantity `three or more nuclei` and unit `nuclei`.
- "per X" after the value is not part of it ("100 µL per well" gives
  `100 µL`). A unit written with a slash is part of it (`cells/well`, `mg/kg`).

**Fields:**
- `quantity`: the value with its unit and any attached comparator or qualifier,
  copied. For a count of things, the quantity runs from the number to the
  counted noun. Examples: `250 µL`, `37 °C`, `< 0.05`,
  `approximately 200 cells`, `2 × 10^4 cells/well`, `8 mice`,
  `five female rats`, `1:1000`, `96-well`.
- `unit`: everything after the number inside the quantity, copied (`µL`, `°C`,
  `cells/well`, `female rats`, `well`); `""` when there is none (`1:1000`,
  `< 0.05`, `n = 6`). v1.4:
  - words before the number are not the unit: `day 3`, `PND 21`, `postnatal
    day 7`, `passage 5` and a magnification written before its number have unit
    `""`;
  - the unit never starts with a hyphen: `8-week-old` gives `week-old`,
    `10-fold` gives `fold`;
  - "old" right after an age belongs to it: "8 weeks old" gives quantity
    `8 weeks old` and unit `weeks old`.
  - v1.5: a comparator after the number is not the unit: `three or more
    nuclei` gives `nuclei`, `5% or more` gives `%`.
- `entity`: the material or object that has the quantity, only when named in the
  same clause:
  - substances, solutions, samples, animals, containers, devices;
  - not steps or processes: in "denaturation at 95 °C", `denaturation` is not
    an entity.

  Span: the head noun plus the nouns that form its name, without determiners,
  adjectives or brand names ("200 µL of cold ProBrand lysis buffer" gives
  `lysis buffer`). Otherwise `""`.

  **Count notation has no entity (v1.4).** `n = 6` has entity and property
  `""`, also when the counted noun is in the clause ("Males (n = 44)"): the
  counts task says what n counts.

  **Parameters of a step have no entity (v1.3).** Durations, temperatures,
  centrifugal speeds, cycle and repetition counts describe the step, not a
  material: "cells were incubated for 24 h at 37 °C", "samples were stored at
  −80 °C", "centrifuged at 3000 × g" give `entity` `""`. Exceptions:
  - ages keep their subject: "8-week-old mice", "mice aged 12 weeks", "larvae at
    5 days post-fertilization" give entity `mice`, `mice`, `larvae`;
  - a property named for a material keeps it: "a water temperature of 21 °C"
    gives entity `water` and property `water temperature` or `temperature`.
- `property`: the property phrase when named, head noun plus compound nouns
  (`volume`, `dose`, `temperature`, `concentration`, `magnification`,
  `confluence`, `energy density`, `litter size`); otherwise `""`.

Not quantities:
- enumerators and ordinal labels ("(1)", "Group 2", "step 3");
- labels where digits are fused to letters (`PN21`, `F1`, `OD600`, `CD4`);
- reference numbers ("[12]", "(34)");
- figure, table, section or equation numbers;
- catalogue, lot, model or clone numbers;
- RRIDs, accession numbers;
- strain, gene or protein names with digits (`C57BL/6J`, `IL-6`, `CD4`);
- primer sequences, software versions, years, dates and clock times
  ("17:00", "11 am");
- test names (`two-way ANOVA`);
- constants of a formula ("multiplied by 100", "divided by 2"), geographic
  coordinates, and ordinal words ("the seventh day") (v1.4).

## 7. Self-check before writing a line

- Every string is a verbatim substring of the passage.
- Every number of a count is in its quote (in digits or words).
- Every count has a `stage` (v1.3); `""` when the passage gives no cue.
- A count whose unit the passage does not state has unit `""`, not a skip (v1.4).
- Units list distinct forms; types come from the inventory.
- Counts, relations and quantities are in text order.
- A task you could not do fully is in `skip`, not left half done.

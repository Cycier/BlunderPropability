# Predicting blunders in online chess

**University of St. Gallen — Fundamentals of Data Science, Fall 2026**  
**Deadline: 30 November 2026**

We predict whether a player's next move will be a blunder using information available **before that move**. Our main question is whether simple measurements of the position improve prediction beyond ratings, time control, clocks and game stage. This is a prediction project; the models do not establish causal effects.

One row is one position before one player's move, called a **ply**. We keep complexity decomposed into individual features rather than creating one combined complexity score. Predicting how an opponent exploits a mistake is outside this project's scope.

## Project structure

```text
Python Scripts/
    PullLichessData.py             Original game collector
    Complexity.py                 Position features and Stockfish labels
notebooks/
    01_cleaning.ipynb              Clean rows and calculate past-move history
    02_preprocessing.ipynb         Define predictors and split entire games
    03_pipeline_models.ipynb       Train, compare and evaluate models
data/
    9kGames/                      Three frozen input PGNs, 3,000 games each
    600kMovesDataBasis/            Three original raw position CSVs
    PreprocessedData/             cleaned_all.csv, train.csv, test.csv
    FullResult/                   Preserved completed results
stockfish/                        Stockfish binary, licence and authors
requirements.txt                  Python dependencies
README.md
```

The exact pre-cleanup project is preserved separately at `../BACKUP1/`, including hidden files, Git history, the original 90,000-game pool, old scripts, complete run records and all original results. The active folder keeps the five analysis stages and the data they need. Git history and the existing Python environment remain in the active project.

## 1. Collect games — PullLichessData.py

The collector reads the compressed Lichess archive and saves a PGN for each time control. A PGN records the moves, ratings, game ID, metadata and after-move clock annotations.

The commented script follows seven steps:

1. Set the month, time controls, sample size, scan limit, seed and output path.
2. Read the archive one game at a time.
3. Read and check game headers.
4. Maintain a random candidate pool for each time control.
5. Validate the sampled games, including moves and clocks.
6. Save the accepted PGNs and a game-metadata CSV.
7. Open the local or online compressed archive and run these steps.

The historical collection used October 2026, seed **2026**, a scan limit of **1,000,000 archive games** and **30,000 accepted games per control**: 1+0, 5+0 and 10+0. The available pool covers **1 October 2026, 00:00:02–10:45:57 UTC**, rather than the entire month.

The final dataset uses a fixed **9,000-game subset** of that pool. These exact games are in `data/9kGames/`, in the same order as the raw position CSVs. The original 90,000 PGNs remain in `BACKUP1/data/90kGames/`. The collector retains its original 30,000-per-control target, now uses seed **42** for future sampling, and writes a new pool to `data/90kGames/` if run again. It does not automatically recreate the later subset selection.

No download is needed to use the supplied data. The collector refuses an existing output folder to protect earlier PGNs.

## 2. Calculate positions — Complexity.py

`python-chess` reads each frozen PGN and reconstructs the board before each played move. It supplies legal moves, pieces and attack information. One local Stockfish engine analyzes the positions sequentially.

The script keeps its six feature/result groups:

| Group | What it contains |
|---|---|
| Move features | Legal moves, captures, checks, checking captures, quiet moves, promotions and castling moves |
| Board features | Material, piece counts, pawn structure, king safety, castling rights, pinned/attacked/hanging pieces and rooks on open files |
| Game features | Mover rating, opponent rating, rating difference and starting time |
| Clock features | Available pre-move clocks, clock difference, time fraction, log time, low-time indicator and previous own-move duration |
| Move number | Full-move number as a measure of game stage |
| Stockfish results | Pre-move evaluation, played-move evaluation and the blunder label |

Ordinary features are defined separately, placed in a function list, and collected by group. `get_all_features()` combines the first **59** measurements. The pre-move engine evaluation gives **60 raw candidate predictors**. IDs, FEN, played moves and evaluation diagnostics are metadata, not additional predictors.

**Engine protocol:** Stockfish **19**, **100,000 nodes per search**, **one thread**, **128 MiB hash**, **MultiPV 1**, no Syzygy tablebases, full game history and fresh search state for each search. A node budget is not a fixed depth. The engine first searches the pre-move board for the best continuation. If the played move differs, it searches the same board restricted to that move. Both scores use the mover's perspective.

For two ordinary centipawn scores:

```python
eval_loss_cp = best_cp - played_cp
y = int(eval_loss_cp > 200)
```

Exactly 200 cp is not a positive. Mate scores use separate rules: losing a reported winning mate or newly allowing a losing mate is a blunder; retained winning mates and already forced losses are not. Mate-distance changes are ignored. Contradictory losing-mate evaluations remain unclassified. We do not replace mate scores with artificial centipawn values.

PGN clocks are **after-move** values. The features use earlier annotations already available at the current turn. The current played move and its thinking time never enter the pre-move predictors.

The supplied engine is for **Linux x86-64**. On another operating system, install the appropriate Stockfish version and edit `STOCKFISH_PATH`. The licence is preserved in `stockfish/Copying.txt`; the matching source distribution is available from the [official Stockfish 19 release](https://github.com/official-stockfish/Stockfish/releases/tag/sf_19) and in the full backup.

The script writes the raw CSVs to `data/600kMovesDataBasis/`. It refuses an existing output folder. Existing CSVs do not need to be regenerated.

## 3. Clean the positions — 01_cleaning.ipynb

The notebook reads the three original raw CSVs:

| Control | Games | Raw positions |
|---|---:|---:|
| 1+0 | 3,000 | 194,221 |
| 5+0 | 3,000 | 202,576 |
| 10+0 | 3,000 | 190,030 |
| Total | 9,000 | 586,827 |

It removes invalid/duplicate rows, checks clocks chronologically, drops rows without a target and removes outcome metadata from the predictor data. From the first suspicious clock onward, the remaining positions in that game are excluded. Expected opening clock gaps remain missing. This is a conservative rule; clock adjustments are not necessarily recording errors.

Before removing rows with unknown labels, the notebook calculates four past-only history features:

- The opponent's previous blunder label, at `ply - 1`.
- The mover's previous blunder label, at `ply - 2`.
- The mover's earlier blunder count.
- The opponent's earlier blunder count.

Opening history is zero because no previous move exists. An existing earlier move with an unknown label remains unknown. A cumulative count becomes missing if its relevant earlier history contains an unknown label. These features assume previous Stockfish-derived labels are available when predicting the current move. They are evaluated as a separate extension.

Cleaning excludes **3,962 clock-affected positions** and **80 unclassified mate contradictions**, leaving **582,785 positions from all 9,000 games**, including **66,896 blunders**. Negative evaluation losses and extreme scores are retained: finite searches can disagree. Missing pre-move evaluations remain missing and have a `pre_eval_cp_missing` flag.

The output is `data/PreprocessedData/cleaned_all.csv`. It retains `game_id`, `ply` and `player_to_move` as metadata. These are not model predictors. No imputation or scaling is fitted during cleaning.

## 4. Prepare training and test data — 02_preprocessing.ipynb

The notebook selects the named predictors, creates two time-control dummies and splits **whole games** with seed **42**, balancing controls. The supplied CSVs were generated with the original seed **72**; the table below describes those existing files. `tc_60+0` and `tc_600+0` encode the three controls; a 300+0 game has both dummies equal to zero. The numeric starting time is not used as the selected time-control predictor.

| Split | Games | Positions | Games per control |
|---|---:|---:|---:|
| Training | 7,200 | 465,788 | 2,400 |
| Test | 1,800 | 116,997 | 600 |

The supplied files' game assignments, row order, original predictors and targets match the completed experiment. Rerunning this notebook with seed **42** creates different game assignments; position counts and subsequent model results can change. The notebook saves only `train.csv` and `test.csv` in `data/PreprocessedData/`. Each file retains IDs and history metadata so a separate split record or history sidecar is unnecessary.

Subsequent exploration uses training games only. Missing values are left for the model pipelines to handle inside their fitting folds.

## 5. Fit and evaluate models — 03_pipeline_models.ipynb

The main feature comparisons are:

| Group | Inputs | Selected columns |
|---|---|---:|
| M1 | Ratings, time-control dummies, clocks and move number | 10 |
| M2 | M1 plus the existing move/board subset | 48 |
| M3 | M2 plus pre-move Stockfish evaluation | 49 |

These selected lists are unchanged from the completed run. They do not include every raw feature. Aggregate material and queen counts do not preserve every detail of the omitted piece composition; the exclusions are a modelling choice.

M1–M3 are compared with ridge logistic regression at fixed **C = 1**. The wider model comparison uses M3: constant training-frequency baseline, logistic regression penalties, neural networks, random forest and histogram gradient boosting. Median imputation, missingness indicators and scaling are fitted inside each fitting fold for the models that need them. Tree models handle missing values directly.

Future runs use **five game-grouped CV folds**, seed **42**, estimator/sampler seeds **42**, and the retained full search budgets. The completed experiment used seed **72** for its CV folds. The budgets are: **30 trials** for each of three logistic studies, random forest and histogram boosting; **20 neural-network trials** with at most 60 epochs and patience 5. The untuned network has at most 200 epochs and patience 15. The readable default is serial execution (`N_JOBS = 1`). The random-forest search remains **100–500 trees**; its selected value of **500** reached the upper bound, and larger forests were not tested.

The primary model is selected using unrounded mean training-CV log loss. The lag extension then compares the same family and hyperparameters, on identical rows and folds, before final testing. Both planned variants use the same held-out rows. The confusion matrices use the fixed scenario **FP cost 1 / FN cost 3**, giving threshold **0.25**; these costs are assumptions, not estimated user costs.

The notebook writes five useful CSVs to the fixed `data/NewResults/` folder when rerun. It creates no manifests, trial databases, timestamped directories or fitted-model checkpoints. Existing completed results in `data/FullResult/` are never overwritten by this notebook. Running all model searches again can take many hours.

## Completed results

The original full-budget run completed on **28 November 2026** in **14 hours 30 minutes 47 seconds**, with **200 tuning trials**. Its primary model was tuned histogram gradient boosting. The current analysis excludes one 30-trial model family, so a future full run contains **170 tuning trials** and the retained model-comparison table has **14 candidates**. The primary winner and its reported test results are unchanged. The complete original run remains in `BACKUP1`.

| Held-out variant | Log loss ↓ | ROC AUC ↑ | Average precision ↑ | Brier ↓ |
|---|---:|---:|---:|---:|
| Constant training blunder rate | 0.35657 | 0.50000 | 0.11487 | 0.10167 |
| Primary model without lags | 0.29797 | 0.79034 | 0.31447 | 0.08941 |
| Planned lag extension | 0.29019 | 0.80677 | 0.34746 | 0.08706 |

`data/FullResult/` contains a presentation copy of the completed notebook filtered to the retained model families, the corresponding result tables, test predictions and both fitted models. These are the completed experiment's outputs. The simplified source notebooks have been checked separately; the historical outputs are not presented as a new full training run of the refactored code.

Every original X/y value, game assignment, row order and lag feature was compared with the completed experiment. The retained model scores, test predictions and fitted models remain unchanged; the model-comparison table and notebook presentation were filtered to exclude the removed family. A future rerun on another CPU or with different scheduling can still have numerical differences, especially during adaptive hyperparameter search.

## Seeds and reproducibility

On **30 November 2026**, all random seeds in the **active scripts and notebooks** were standardized to **42**, after the completed analysis, so collection, the train/test split, grouped CV, estimators and Optuna use the same seed value for future runs. `Complexity.py` and cleaning do not use random sampling and need no seed.

The supplied data, saved models, scores and displayed outputs were **not regenerated**. They retain their original provenance: collection seed **2026**, train/test and CV seeds **72**, and estimator/Optuna seeds **42**. The fixed 9,000-game selection is also unchanged. Historical code in `data/FullResult/executed_notebook.ipynb` and `../BACKUP1/` retains the original settings.

Changing a seed changes future samples, game assignments or CV folds, so rerunning the updated code can produce different results. Running 03 alone uses the supplied split with new seed-42 CV folds; rerunning 02 first also creates a new seed-42 holdout. Fixed seeds support repeatability with the same inputs, row order and environment; they do not guarantee identical results across different machines or library versions.

## Running the project

Use **Python 3.12**, install `requirements.txt` into a project environment, and select that environment in the notebook editor. Run notebooks with `notebooks/` as the working directory. Python scripts locate their data relative to their own project folder.

With the supplied data, start at the desired stage: cleaning and preprocessing do not need another download or engine run. To inspect the completed results, open `data/FullResult/executed_notebook.ipynb` or its CSV tables. To repeat model fitting, run `03_pipeline_models.ipynb`; its settings are ordinary editable values at the top. Generated cleaned/train/test CSVs are replaced only when those notebooks are explicitly run.

The `.gitignore` excludes `data/`. Share the data and results alongside the repository; a Git push alone does not include them. Recreate virtual environments on another computer rather than copying `.venv`.

## Interpretation and course notes

Positions within games can remain dependent after feature extraction, which is why both holdout and CV keep games together. Repeated players can cross the game split, so these are results on unseen games, not necessarily unseen players or future months. Finite-budget engine evaluations introduce label uncertainty. CV scores used for tuning are selection scores; held-out results evaluate the fixed procedure.

Topic approval is confirmed. [Related prediction work](https://github.com/pm4o/Skill-Aware-Chess-Mistakes-Prediction) exists; no originality claim is made here.

AI tools assisted with code drafting, refactoring and checks. Include the course-required AI-use statement in the submission, and ensure the team can explain the methods and results.

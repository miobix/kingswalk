# DATA (contract: every data source, its terms, and how it gets here)

| Source | What | Terms | How it is fetched | Committed? |
|---|---|---|---|---|
| **Rieth et al. (2017)**, Harvard Dataverse, DOI [10.7910/DVN/6C3JR1](https://doi.org/10.7910/DVN/6C3JR1), v1.0 | 4 `.RData` files: fault-free and faulty (IDV 1-20), training and testing, 500 runs each | Public domain dedication; no warranty; use or citation shall not imply endorsement by Pacific Science & Engineering Group | By hand in a browser (Dataverse challenges scripted downloads); "Access Dataset > Download ZIP" into `data/raw/`, unzip there, then `python -m kingswalk.rieth` | No (1.4 GB); md5 of each file recorded in `kingswalk/rieth.py`. The recorded demo commits only the trends around its 8 hand-picked alarms, which the dedication allows |
| **Our simulator runs** | any fault, seed, length | ours (simulator under its own licence, `sim/LICENSE`) | `python -m kingswalk.sim` in the image | Seeds and code only |
| **Plant graph** (`data/plant_graph.json`) | the TEP flowsheet as nodes and edges: units, valves, sensors, the 20 control functions | ours, authored from Downs and Vogel (1993) as reproduced in McAvoy and Ye (1994, Fig. 1), the model code in `sim/teprob.f` and the controllers in `sim/temain_mod.f` | in the repo; `python -m kingswalk.graph load` puts it in Postgres | Yes |
| **TEP DEXPI 2.0 process model**, pyDEXPI repo @ `309f1433` (v2.1.0), folder `data/dexpi_process_examples/Tennessee Eastman - Semantum export/` | 40 process steps, 43 connections, diagram, heat and mass balance | **None stated for this part.** A Semantum Model Broker export with no notice in the file; the folder's README and NOTICE give no licence for it (NOTICE licenses another example, CC BY 4.0); the repo's AGPL-3.0 covers the software and cannot license a third party's export; the vendor's and dexpi.org's sites state no terms | `python -m kingswalk.dexpi fetch` (raw.githubusercontent.com at the pinned commit; no robots.txt there) into git-ignored `data/raw/dexpi/`, sha256-checked | **No.** Local evaluation only: used to cross-check the authored graph; neither the file nor anything derived from it is committed, rendered or served |
| **Procedure records** (`procedures/`) | plant brief, authoring template and prompts; 104 alarm response records and 104 distractor procedures | ours, written by a tool-less agent from the brief and template only (unit 18) | in the repo | Yes |
| **Snowflake arctic-embed-m-v2.0**, Hugging Face @ `95c27414` | text embedding model, its published ONNX export and tokenizer | Apache 2.0 | `python -m kingswalk.embed fetch` into git-ignored `data/raw/models/`; `verify` checks both files against the sha256 in `kingswalk/embed.py` | No (1.2 GB) |

Expected sha256 of the DEXPI files (also in `kingswalk/dexpi.py`):

| File | Bytes | sha256 |
|---|---|---|
| `TennesseeEastman-vpd-enriched.xml` | 1,231,552 | `07b2813114057f4cd50417b2ca8a6d5a48a7f5ddf8eed75199eaeec6d03d4590` |
| `TennesseeEastmanHMB.xlsx` | 12,347 | `4cf820ef371a15e67123c12de564f6fed82daf58fe93b7a69da3a772b4802a76` |

Expected md5 (equal to Dataverse's checksums):

| File | md5 |
|---|---|
| `TEP_FaultFree_Training.RData` | `ec126484534331f85001d8c4ebce6d17` |
| `TEP_Faulty_Training.RData` | `c5f594d54c47e620ff877feb58407fda` |
| `TEP_FaultFree_Testing.RData` | `38ad9810fc871026157086ae2c2f0ee9` |
| `TEP_Faulty_Testing.RData` | `556bdb64c83021bc0c5f92e427753565` |

## Citations
- Downs, J. J. and Vogel, E. F. (1993). A plant-wide industrial process control problem. *Computers & Chemical
  Engineering* 17(3), 245-255.
- McAvoy, T. J. and Ye, N. (1994). Base control for the Tennessee Eastman problem. *Computers & Chemical
  Engineering* 18(5), 383-413 (Fig. 1 reproduces the Downs and Vogel flowsheet).
- Rieth, C. A., Amsel, B. D., Tran, R. and Cook, M. B. (2017). Additional Tennessee Eastman Process Simulation Data for
  Anomaly Detection Evaluation. Harvard Dataverse, V1. https://doi.org/10.7910/DVN/6C3JR1
- Braatz group's closed-loop TEP code, as vendored in `sim/` (see `docs/SPEC.md` §1).

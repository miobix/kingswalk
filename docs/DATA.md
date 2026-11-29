# DATA (contract: every data source, its terms, and how it gets here)

| Source | What | Terms | How it is fetched | Committed? |
|---|---|---|---|---|
| **Rieth et al. (2017)**, Harvard Dataverse, DOI [10.7910/DVN/6C3JR1](https://doi.org/10.7910/DVN/6C3JR1), v1.0 | 4 `.RData` files: fault-free and faulty (IDV 1-20), training and testing, 500 runs each | Public domain dedication; no warranty; use or citation shall not imply endorsement by Pacific Science & Engineering Group | By hand in a browser (Dataverse challenges scripted downloads); "Access Dataset > Download ZIP" into `data/raw/`, unzip there, then `python -m kingswalk.rieth` | No (1.4 GB); md5 of each file recorded in `kingswalk/rieth.py` |
| **Our simulator runs** | any fault, seed, length | ours (simulator under its own licence, `sim/LICENSE`) | `python -m kingswalk.sim` in the image | Seeds and code only |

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
- Rieth, C. A., Amsel, B. D., Tran, R. and Cook, M. B. (2017). Additional Tennessee Eastman Process Simulation Data for
  Anomaly Detection Evaluation. Harvard Dataverse, V1. https://doi.org/10.7910/DVN/6C3JR1
- Braatz group's closed-loop TEP code, as vendored in `sim/` (see `docs/SPEC.md` §1).

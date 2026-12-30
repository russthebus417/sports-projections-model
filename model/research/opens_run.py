import traceback, json
import numpy as np, pandas as pd
from research.factor_lab import say, D
L = pd.read_csv(D / "cbb_lines2.csv.gz"); say("cbb", list(L.columns), L.head(2).to_dict("records"), len(L)); 
j = json.load(open(D / "cfb_lines.json")); say("cfb", type(j).__name__, len(j)); x = list(j.items())[:2] if isinstance(j, dict) else j[:2]; say(str(x)[:900])

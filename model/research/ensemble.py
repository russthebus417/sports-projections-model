"""Chronological, research-only forecast combination. Market is an external benchmark."""
from __future__ import annotations
import numpy as np
import pandas as pd

def mse(y,p): return float(np.mean((np.asarray(y)-np.asarray(p))**2))
def score(y,p):
    return {"n":len(y),"rmse":round(float(np.sqrt(mse(y,p))),4),
            "mae":round(float(np.mean(np.abs(np.asarray(y)-np.asarray(p)))),4)}

def project_simplex(v):
    """Euclidean projection onto nonnegative weights summing to one."""
    u=np.sort(v)[::-1]; css=np.cumsum(u)-1
    pos=np.flatnonzero(u-css/np.arange(1,len(u)+1)>0)[-1]
    return np.maximum(v-css[pos]/(pos+1),0)

def fit_weights(x,y):
    # Convex least squares, mildly shrunk toward one vote per independent cluster.
    # Fixed regularization, not tuned on holdout.
    e=x-np.asarray(y)[:,None]; gram=e.T@e/len(e)
    k=x.shape[1]; prior=np.full(k,1/k)
    lam=.01*max(float(np.mean(np.diag(gram))),1e-8)
    # Center on the simplex: common forecast error cannot affect the gradient.
    z=e-e.mean(1,keepdims=True); g=z.T@z/len(z)+lam*np.eye(k)
    b=z.T@e.mean(1)/len(z)-lam*prior
    lip=max(float(np.linalg.eigvalsh(g)[-1]),1e-8)
    w=prior.copy()
    for _ in range(2000):
        new=project_simplex(w-(g@w+b)/lip)
        if np.max(np.abs(new-w))<1e-10: break
        w=new
    return new

def safe_corr(a,b):
    return float(np.corrcoef(a,b)[0,1]) if np.std(a)>1e-9 and np.std(b)>1e-9 else None

def combine(dev,test,ydev,ytest,day,paired_ci):
    """Inputs are forecasts fixed before the *weight* validation segment, with matching rows.
    Returns report and per-game holdout raw forecasts. Never uses test outcomes to fit.
    """
    names=list(dev)
    if names!=list(test) or not names: raise ValueError("forecast columns must match")
    x=np.column_stack([dev[k] for k in names]); t=np.column_stack([test[k] for k in names])
    y=np.asarray(ydev,float); yt=np.asarray(ytest,float)
    if min(len(y),len(yt))<30 or not all(np.isfinite(v).all() for v in (x,t,y,yt)):
        raise ValueError("insufficient finite aligned forecasts")
    # A close absolute forecast distance AND high error correlation identifies duplicates.
    # Complete linkage avoids a chain of similar models merging distant endpoints.
    threshold=max(.1,.025*np.sqrt(mse(y,x[:,0])))
    dist=np.sqrt(np.mean((x[:,:,None]-x[:,None,:])**2,axis=0))
    cor=[[safe_corr(x[:,i]-y,x[:,j]-y) for j in range(len(names))] for i in range(len(names))]
    def duplicate(i,j):
        return dist[i,j]<1e-9 or (dist[i,j]<=threshold and cor[i][j] is not None and cor[i][j]>=.995)
    groups=[]
    for i in range(len(names)):
        group=next((g for g in groups if all(duplicate(i,j) for j in g)),None)
        if group is None: groups.append([i])
        else: group.append(i)
    # Choose best representative of each duplicate cluster on weight validation only.
    reps=[min(g,key=lambda i:mse(y,x[:,i])) for g in groups]
    xv,tv=x[:,reps],t[:,reps]
    w=fit_weights(xv,y); pv=xv@w; pt=tv@w
    strongest=min(range(len(names)),key=lambda i:mse(y,x[:,i]))
    vd=np.std(xv,axis=1); td=np.std(tv,axis=1)
    lo,hi=np.quantile(vd,[1/3,2/3])
    buckets=[]
    if len(reps)>1 and hi-lo>1e-9:
        for label,vm,tm in (("low",vd<=lo,td<=lo),("middle",(vd>lo)&(vd<=hi),(td>lo)&(td<=hi)),("high",vd>hi,td>hi)):
            buckets.append({"agreement":label+"_disagreement","validation":score(y[vm],pv[vm]) if vm.any() else None,
                            "holdout":score(yt[tm],pt[tm]) if tm.any() else None})
    weights={k:0. for k in names}
    weights.update({names[i]:float(v) for i,v in zip(reps,w)})
    signals={}
    for i,k in enumerate(names):
        # Compare each raw model with consensus on unusually divergent predictions.
        # Threshold fixed on validation and minimum absolute difference avoids zero-gap subsets.
        cut=max(.5,float(np.quantile(np.abs(x[:,i]-pv),.9)))
        mask=np.abs(t[:,i]-pt)>=cut
        signals[k]={"validation_gap_threshold":round(cut,4),"holdout_n":int(mask.sum())}
        if mask.sum()>=30:
            signals[k].update({"raw":score(yt[mask],t[mask,i]),"ensemble":score(yt[mask],pt[mask]),
                               "raw_mse_gain_ci":paired_ci(np.asarray(day)[mask],yt[mask],t[mask,i],pt[mask])})
    report={"weights":weights,"clusters":[{"representative":names[r],"members":[names[i] for i in g]} for r,g in zip(reps,groups)],
            "duplicate_distance_threshold":round(threshold,4),
            "validation_error_correlation":{k:{q:None if cor[i][j] is None else round(cor[i][j],5) for j,q in enumerate(names)} for i,k in enumerate(names)},
            "validation_prediction_distance":{k:{q:round(float(dist[i,j]),4) for j,q in enumerate(names)} for i,k in enumerate(names)},
            "model_scores":{k:{"validation":score(y,x[:,i]),"holdout":score(yt,t[:,i])} for i,k in enumerate(names)},
            "best_single_validation":names[strongest],
            "ensemble":{"validation":score(y,pv),"holdout":score(yt,pt),
                        "gain_vs_best_single_ci":paired_ci(day,yt,pt,t[:,strongest]),
                        "gain_vs_score_only_ci":paired_ci(day,yt,pt,t[:,0])},
            "equal_cluster_average":{"validation":score(y,xv.mean(1)),"holdout":score(yt,tv.mean(1))},
            "disagreement_cutoffs":[float(lo),float(hi)],"disagreement_buckets":buckets,
            "outlier_signals":signals,
            "confidence_note":"Disagreement is measured, not assumed to imply lower accuracy. No automatic confidence or bet adjustment."}
    rows=pd.DataFrame({**{k:t[:,i] for i,k in enumerate(names)},"ensemble":pt,"disagreement":td})
    return report,rows,pv

"""Inference-only, plain JSON weights. No task names, labels or paths in features."""
import math

FEATURES = ('inverse_distance','inverse_reg_depth','on_control','on_observed_bit',
            'both_paths','unique_driver','uncertain','guard_active','wave_available',
            'near_first_failure','differential_support','multiple_observations')

def vector(row):
    if set(row) != set(FEATURES):
        raise ValueError('feature schema mismatch')
    x=tuple(row[k] for k in FEATURES)
    if not all(type(v) in (int,float) and math.isfinite(v) and 0<=v<=1 for v in x):
        raise ValueError('expected [0,1] features')
    return x

def score(model, row):
    w=model['weights']
    if model['features']!=list(FEATURES) or len(w)!=len(FEATURES) or not all(
        type(v) in (float,int) and math.isfinite(v) and abs(v)<1e4 for v in w):
        raise ValueError('bad model')
    return round(math.fsum(a*b for a,b in zip(w,vector(row))),8)

def groups(model, rows):
    bins={}
    for i,row in enumerate(rows):
        bins.setdefault(score(model,row),[]).append(i)
    return [bins[k] for k in sorted(bins, reverse=True)]

"""Bounded as-of daily Ledoit-Wolf covariance and intercept OLS market beta."""
from datetime import timedelta
import numpy as np
import polars as pl
from sklearn.covariance import LedoitWolf


def estimate(history, symbols, at, spec):
    symbols=sorted(set(symbols) | {spec.benchmark})
    if len(symbols)>spec.max_symbols:
        raise ValueError("risk symbol budget exceeded")
    end=at.replace(hour=0,minute=0,second=0,microsecond=0)
    dates=[end-timedelta(days=i) for i in reversed(range(spec.lookback_days))]
    frame=pl.scan_parquet(history).filter(pl.col("symbol").is_in(symbols)
        &pl.col("return_time").is_between(dates[0],end,closed="both")
        &(pl.col("known_at")<=at)).select("return_time","known_at","symbol","simple_return")
    # Projection/filter before collect, plus a hard row bound before materialization.
    cap=spec.max_symbols*spec.lookback_days
    if frame.select(pl.len()).collect(engine="streaming").item()>cap:
        raise ValueError("risk window row budget/duplicate keys exceeded")
    rows=frame.collect(engine="streaming").to_dicts()
    series={s:{} for s in symbols};bad=set()
    for row in rows:
        s=row["symbol"];t=row["return_time"];v=row["simple_return"]
        if t in series[s] or v is None or not np.isfinite(v) or v<=-1 or t not in dates:
            bad.add(s)
        series[s][t]=v
    excluded={s:"incomplete_or_invalid_daily_window" for s in symbols if s in bad or set(series[s])!=set(dates)}
    if spec.benchmark in excluded:
        raise ValueError("benchmark daily risk history unavailable")
    names=[s for s in symbols if s not in excluded]
    x=np.array([[series[s][t] for s in names] for t in dates],dtype=np.float64)
    benchmark=x[:,names.index(spec.benchmark)]
    centered=benchmark-benchmark.mean();denom=float(centered@centered)
    if denom<=1e-18:
        raise ValueError("benchmark variance unavailable; beta is not zero")
    fit=LedoitWolf(assume_centered=False).fit(x)
    covariance=fit.covariance_*spec.annual_days
    beta=((x-x.mean(axis=0)).T@centered)/denom
    if not np.isfinite(covariance).all() or not np.isfinite(beta).all():
        raise ValueError("nonfinite risk estimate")
    return {"version":"risk-estimate/v1","as_of":at.isoformat(),"window_start":dates[0].isoformat(),
        "window_end":end.isoformat(),"observations":spec.lookback_days,"symbols":names,
        "annual_covariance":covariance.tolist(),"beta":beta.tolist(),
        "annual_volatility":np.sqrt(np.diag(covariance)).tolist(),"shrinkage":float(fit.shrinkage_),
        "excluded":excluded,"benchmark":spec.benchmark,"annual_days":spec.annual_days,
        "limitation":"Estimated risk is not a realized-volatility or drawdown guarantee"}


def portfolio_risk(model, weights):
    if any(s not in model["symbols"] and abs(w)>1e-12 for s,w in weights.items()):
        return {"volatility":None,"beta":None,"status":"unknown_held_risk"}
    w=np.array([weights.get(s,0.) for s in model["symbols"]])
    cov=np.array(model["annual_covariance"])
    return {"volatility":float(np.sqrt(max(0.,w@cov@w))),"beta":float(w@np.array(model["beta"])),"status":"estimated"}

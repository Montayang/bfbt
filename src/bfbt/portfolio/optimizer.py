"""One convex solver shared by templates; it never owns positions or executes fills."""
import numpy as np
import cvxpy as cp
from bfbt.portfolio.risk_model import portfolio_risk


def allocate(model, selected, current, spec, *, side, cost_rate, baseline=False, margin_fraction=None, leverage=1.):
    if not np.isfinite(cost_rate) or cost_rate<0:
        raise ValueError("finite nonnegative transaction cost required")
    if not np.isfinite(leverage) or leverage<=0 or (margin_fraction is not None and (not np.isfinite(margin_fraction) or margin_fraction<0)):
        raise ValueError("finite margin budget and positive leverage required")
    names=sorted(set(selected)|set(current))
    if len(names)>spec.max_symbols:
        raise ValueError("allocation symbol budget exceeded")
    if any(s not in model["symbols"] for s in names):
        return {"status":"input_invalid","reason":"unknown_held_risk","weights":None,"attempts":[]}
    if not names or not selected:
        return {"status":"infeasible","reason":"no_eligible_candidates","weights":None,"attempts":[]}
    ix=[model["symbols"].index(s) for s in names]
    cov=np.array(model["annual_covariance"])[np.ix_(ix,ix)]
    beta=np.array(model["beta"])[ix]
    old=np.array([current.get(s,0.) for s in names])
    attempts=[]
    for tier in ((1.,) if baseline else spec.tiers):
        gross=spec.gross*tier
        targets={"long":gross if side=="long" else 0. if side=="short" else gross/2,
                 "short":gross if side=="short" else 0. if side=="long" else gross/2}
        groups={d:[i for i,s in enumerate(names) if selected.get(s)==sign] for d,sign in (("long",1),("short",-1))}
        if baseline:
            w=np.zeros(len(names))
            for d,sign in (("long",1),("short",-1)):
                if targets[d] and not groups[d]:
                    return {"status":"infeasible","weights":None,"reason":"missing_side","attempts":[]}
                for i in groups[d]:w[i]=sign*targets[d]/len(groups[d])
            status="baseline"
        else:
            # A structural shortage remains a shortage even when all bounds scale with gross.
            if any(targets[d] and (len(groups[d])*spec.max_weight*tier<targets[d]-spec.tolerance
                or len(groups[d])*spec.min_weight*tier>targets[d]+spec.tolerance) for d in groups):
                attempts.append({"tier":tier,"status":"infeasible","reason":"side_count_bounds"});continue
            variable=cp.Variable(len(names))
            variance=cp.quad_form(variable,cp.psd_wrap(cov))
            constraints=[variance<=spec.max_volatility**2,cp.abs(beta@variable)<=spec.max_beta]
            if margin_fraction is not None:
                constraints.append(cp.norm1(variable)/leverage+cost_rate*cp.norm1(variable-old)<=margin_fraction)
            for i,s in enumerate(names):
                sign=selected.get(s,0)
                if not sign:constraints.append(variable[i]==0)
                else:constraints.extend([sign*variable[i]>=spec.min_weight*tier,sign*variable[i]<=spec.max_weight*tier])
            for d,sign in (("long",1),("short",-1)):
                if groups[d]:constraints.append(cp.sum(sign*variable[groups[d]])==targets[d])
            objective=variance/spec.max_volatility**2+spec.cost_weight*cost_rate*cp.norm1(variable-old)/spec.cost_scale
            problem=cp.Problem(cp.Minimize(objective),constraints)
            try:
                problem.solve(solver=spec.solver,warm_start=False,max_iter=spec.max_iterations,
                    tol_gap_abs=spec.tolerance*.1,tol_feas=spec.tolerance*.1,tol_gap_rel=spec.tolerance*.1,
                    max_threads=1)
            except (cp.error.SolverError,ValueError,TypeError) as exc:
                return {"status":"solver_error","reason":type(exc).__name__,"weights":None,"attempts":attempts}
            status=problem.status
            attempts.append({"tier":tier,"status":status})
            if status==cp.INFEASIBLE:continue
            if status!=cp.OPTIMAL or variable.value is None:
                return {"status":"solver_error","reason":status,"weights":None,"attempts":attempts}
            w=np.asarray(variable.value)
            # Independent numerical checks. Never silently clip a solution into feasibility.
            tolerance=spec.tolerance*10
            errors=[]
            if not np.isfinite(w).all():errors.append("nonfinite")
            if float(w@cov@w)>spec.max_volatility**2+tolerance:errors.append("volatility")
            if abs(float(beta@w))>spec.max_beta+tolerance:errors.append("beta")
            if margin_fraction is not None and np.abs(w).sum()/leverage+cost_rate*np.abs(w-old).sum()>margin_fraction+tolerance:
                errors.append("margin_budget")
            for i,s in enumerate(names):
                sign=selected.get(s,0)
                if not sign and abs(w[i])>tolerance:errors.append("deselection")
                if sign and not spec.min_weight*tier-tolerance<=sign*w[i]<=spec.max_weight*tier+tolerance:errors.append("symbol_bounds")
            for d,sign in (("long",1),("short",-1)):
                if abs(sum(sign*w[i] for i in groups[d])-targets[d])>tolerance:errors.append("side_budget")
            if errors:
                return {"status":"solver_error","reason":"postcheck:"+",".join(sorted(set(errors))),"weights":None,"attempts":attempts}
        weights={s:float(w[i]) if s in selected else 0. for i,s in enumerate(names)}
        risk=portfolio_risk(model,weights)
        cost=float(np.abs(w-old).sum()*cost_rate)
        return {"status":status,"weights":weights,"tier":tier,"gross":float(np.abs(w).sum()),
            "estimated_margin_and_cost":float(np.abs(w).sum()/leverage+cost),"margin_budget":margin_fraction,
            "risk":risk,"estimated_cost":cost,"score":risk["volatility"]**2/spec.max_volatility**2+spec.cost_weight*cost/spec.cost_scale,
            "attempts":attempts,"constraint_slack":{"volatility":spec.max_volatility-risk["volatility"],"beta":spec.max_beta-abs(risk["beta"])},
            "constraint_enforcement":"diagnostic_only" if baseline else "verified_with_numeric_tolerance"}
    return {"status":"infeasible","reason":"all_tiers_infeasible","weights":None,"attempts":attempts}

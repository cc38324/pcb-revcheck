"""Deterministic transient solver for small, explicitly declared linear circuits.

SI/PI on a PCB use a different engine. This module stamps a modified nodal
model with ideal PWL sources and backward-Euler RLC companions; the results
are not a switching-regulator, semiconductor or board model.
"""

from bisect import bisect_right
from math import isfinite
from pathlib import Path
import csv
import re

from ..eda import read_pcb
from ..factory.evidence import demand
from ..geometry import number
from .common import address, read_data, staged, write_data


_ID=re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,39}\Z")
_NODE=re.compile(r"(?:0|[A-Za-z][A-Za-z0-9_]{0,39})\Z")


def _solve(a,b):
    m=[list(row)+[v] for row,v in zip(a,b)]
    n=len(m)
    for j in range(n):
        i=max(range(j,n),key=lambda r:abs(m[r][j]))
        demand(abs(m[i][j])>1e-20,"电路矩阵奇异或病态，检查悬空节点或矛盾的理想电源")
        m[j],m[i]=m[i],m[j]
        v=m[j][j]
        for i in range(j+1,n):
            mult=m[i][j]/v
            if mult:
                for k in range(j+1,n+1):
                    m[i][k]-=mult*m[j][k]
        # Earlier columns are never consulted again.
    ans=[0.0]*n
    for j in range(n-1,-1,-1):
        ans[j]=(m[j][n]-sum(m[j][k]*ans[k] for k in range(j+1,n)))/m[j][j]
    demand(all(isfinite(v) for v in ans),"电路求解结果非有限数")
    return ans


def _source(part,t):
    if "pwl" not in part:
        return part["value"]
    data=part["pwl"]
    i=bisect_right([v[0] for v in data],t)
    if i==0:
        return data[0][1]
    if i==len(data):
        return data[-1][1]
    (a,x),(b,y)=data[i-1:i+1]
    return x+(y-x)*(t-a)/(b-a)


def _inputs(spec):
    demand(spec.get("schema")==1 and isinstance(spec.get("evidence"),str) and spec["evidence"].strip(),
           "电路仿真需要 schema=1 和模型/元件依据")
    elements=spec["parts"]
    demand(isinstance(elements,list) and 1<=len(elements)<=30,"线性求解器支持 1–30 个元件")
    out=[]
    names=set()
    nodes=set()
    for row in elements:
        name,kind,plus,minus=(row[k] for k in ("ref","kind","plus","minus"))
        demand(isinstance(name,str) and _ID.fullmatch(name) and name not in names,
               f"无效或重复的仿真元件 {name}")
        demand(kind in ("R","L","C","V","I") and all(isinstance(v,str) and _NODE.fullmatch(v) for v in (plus,minus))
               and plus!=minus,f"{name} 只能使用线性 R/L/C/V/I，且节点不得相同")
        names.add(name)
        nodes.update((plus,minus))
        data={"ref":name,"kind":kind,"plus":plus,"minus":minus}
        if "pwl" in row:
            demand(kind in ("V","I") and "value" not in row and "initial" not in row,
                   f"{name} 只有独立电源可有分段线性量")
            p=[(number(x,"源时间"),number(y,"源幅值")) for x,y in row["pwl"]]
            demand(p and p[0][0]==0 and all(b[0]>a[0] for a,b in zip(p,p[1:])),
                   f"{name} 源 PWL 必须从 0 开始且时间递增")
            data["pwl"]=p
        else:
            v=number(row["value"],name)
            demand(kind in ("V","I") or v>0,f"{name} 线性参数须为正，使用欧姆、法拉和亨利")
            data["value"]=v
        if kind in ("L","C"):
            data["initial"]=number(row.get("initial",0.0),f"{name} 初始状态")
        out.append(data)
    demand("0" in nodes and 2<=len(nodes)<=17,"求解需要节点 0，最多 16 个非地节点")
    trans=spec["transient"]
    dt, stop=(number(trans[k],k) for k in ("step_s","stop_s"))
    demand(dt>0 and stop>=dt and 1<=stop/dt<=5000+1e-8,"仿真步数应在 1–5000")
    steps=round(stop/dt)
    demand(abs(stop/dt-steps)<1e-8,"stop_s 必须是 step_s 的整倍数")
    observed=spec["observe"]
    demand(isinstance(observed,list) and observed and len(set(observed))==len(observed)
           and all(x in nodes-{"0"} for x in observed),"observe 只能是非重复实际节点")
    return out, sorted(nodes-{"0"}), dt, steps, observed


def solve(spec):
    parts,nodes,dt,count,observed=_inputs(spec)
    indexes={n:i for i,n in enumerate(nodes)}
    currents={v["ref"]:i for i,v in enumerate((p for p in parts if p["kind"] in ("V","L")),len(nodes))}
    order=len(indexes)+len(currents)
    state={p["ref"]:p["initial"] for p in parts if p["kind"] in ("C","L")}
    samples=[]
    for step in range(1,count+1):
        t=step*dt
        a=[[0.0]*order for _ in range(order)]
        b=[0.0]*order
        for p in parts:
            ref,k=p["ref"],p["kind"]
            spl=[(indexes[node],sign) for node,sign in ((p["plus"],1.0),(p["minus"],-1.0)) if node!="0"]
            if k in ("R","C"):
                g=1.0/p["value"] if k=="R" else p["value"]/dt
                for i,u in spl:
                    for j,v in spl:
                        a[i][j]+=g*u*v
                    if k=="C":
                        b[i]+=u*g*state[ref]
            elif k=="I":
                val=_source(p,t)
                for i,u in spl:
                    b[i]-=val*u
            else:
                j=currents[ref]
                for i,u in spl:
                    a[i][j]+=u
                    a[j][i]+=u
                if k=="V":
                    b[j]=_source(p,t)
                else:
                    g=p["value"]/dt
                    a[j][j]-=g
                    b[j]=-g*state[ref]
        x=_solve(a,b)
        for p in parts:
            k=p["kind"]
            if k=="C":
                a,b=(x[indexes[n]] if n!="0" else 0.0 for n in (p["plus"],p["minus"]))
                state[p["ref"]]=a-b
            elif k=="L":
                state[p["ref"]]=x[currents[p["ref"]]]
        samples.append([t,*(x[indexes[n]] for n in observed)])
    checks=[]
    for row in spec.get("checks",[]):
        node=row["node"]
        at,lo,hi=(number(row[k],k) for k in ("time_s","min_v","max_v"))
        i=round(at/dt)
        demand(node in observed and lo<=hi and 1<=i<=count and abs(at/dt-i)<1e-7,
               "检查点必须对齐时间网格且节点已观测")
        v=samples[i-1][1+observed.index(node)]
        checks.append({"node":node,"time_s":at,"actual_v":v,"min_v":lo,"max_v":hi,"ok":lo<=v<=hi})
    return samples,observed,{"engine":"linear RLC / backward Euler", "step_s":dt,"steps":count,
                             "evidence":spec["evidence"],"checks":checks,
                             "ok":all(r["ok"] for r in checks),"production_signoff":False}


def _verify_pins(spec_file,spec):
    b=spec.get("board_binding")
    if not b:
        return None
    source=address(Path(spec_file).resolve().parent,b["project"])
    p=read_pcb(source,b.get("board"))
    for item in b["pins"]:
        demand(p.nets.get((item["ref"],item["pad"]))==item["net"],
               f"仿真绑定未对上实际板脚 {item['ref']}.{item['pad']}")
    demand(bool(b["pins"]),"仿真板级绑定为空")
    return {"source_name":p.name,"pins":b["pins"]}


def simulate(spec_file,out):
    spec=read_data(spec_file)
    binding=_verify_pins(spec_file,spec)
    samples,channels,report=solve(spec)
    report["board_binding"]=binding
    with staged(out) as (tmp,dest):
        o=tmp/"simulation"
        o.mkdir()
        with (o/"waveform.csv").open("w",newline="",encoding="utf-8") as f:
            w=csv.writer(f)
            w.writerow(["time_s",*[f"{x}_v" for x in channels]])
            w.writerows(samples)
        write_data(o/"report.json",report)
        demand(not dest.exists() and not dest.is_symlink(),"输出路径已被占用")
        o.rename(dest)
    return report

"""Make standalone SVG sheets and a comparison index from saved .esch2 files."""
import argparse
from collections import Counter, defaultdict
from html import escape
from pathlib import Path
from xml.etree import ElementTree as E
import math
import re
import time

from geometry import orient,plus
from read_eda import api_point, attributes, documents, json_write, page_rows, pages, project_index

NS = "http://www.w3.org/2000/svg"
E.register_namespace("", NS)
WIRE = "#247049"
INK = "#7f262f"
TEXT = "#182538"
FRAME = "#828c9e"
PIN = "#182538"


def tag(group, kind, content=None, **props):
    e = E.SubElement(group, f"{{{NS}}}{kind}", {k.replace("_","-"):fmt(v) for k,v in props.items()
                     if v is not None})
    if content is not None:
        e.text = str(content)
    return e


def fmt(x):
    if isinstance(x,(int,float)):
        return format(x, ".9g")
    return str(x)


def down(body, x="x", y="y"):
    a,b = api_point(body,x,y)
    return a,-b


def poly(g, pts, color, width=1, fill="none", close=False):
    if len(pts)>1:
        tag(g,"polygon" if close else "polyline",
            points=" ".join(f"{fmt(x)},{fmt(y)}" for x,y in pts),fill=fill,
            stroke=color,stroke_width=width,stroke_linejoin="round",stroke_linecap="round")


def box(g,a,b,color,width=1,fill="none",radius=0):
    x,y = min(a[0],b[0]),min(a[1],b[1])
    tag(g,"rect",x=x,y=y,width=abs(b[0]-a[0]),height=abs(b[1]-a[1]),
        fill=fill,stroke=color,stroke_width=width,rx=radius)


def label(g, value, at, size=8, color=TEXT, align=None, rot=0, bold=False):
    if value in ("",None):
        return
    x,y = at
    align = (align or "").upper()
    anchor = "middle" if align.startswith("CENTER") else "end" if align.startswith("RIGHT") else "start"
    baseline = "central" if "MIDDLE" in align else "hanging" if "TOP" in align else "auto"
    tag(g,"text",value,x=x,y=y,font_size=size,fill=color,text_anchor=anchor,dominant_baseline=baseline,
        font_weight=700 if bold else 400,transform=f"rotate({fmt(-rot)} {fmt(x)} {fmt(y)})" if rot else None)


def shape(g,k,b,base):
    c,w = b.get("strokeColor") or base,b.get("strokeWidth") or 1
    fill=b.get("fillColor") if b.get("fillStyle") not in (None,"NONE","none") else "none"
    if k=="RECT":
        box(g,down(b,"dotX1","dotY1"),down(b,"dotX2","dotY2"),c,w,fill,b.get("radiusX") or 0)
    elif k=="POLY":
        pts=[down({**p,"yAxisDirection":b.get("yAxisDirection")}) for p in b["points"]]
        poly(g,pts,c,w,fill,b.get("closed",False))
    elif k=="CIRCLE":
        x,y=down(b,"centerX","centerY")
        tag(g,"circle",cx=x,cy=y,r=b["radius"],stroke=c,stroke_width=w,fill=fill)
    elif k=="LINE":
        poly(g,[down(b,"startX","startY"),down(b,"endX","endY")],c,w)
    elif k=="ARC":
        a,m,z=[down(b,q+"X",q+"Y") for q in ("start","refer","end")]
        ax,ay=a;mx,my=m;zx,zy=z
        denom=2*(ax*(my-zy)+mx*(zy-ay)+zx*(ay-my))
        if abs(denom)<1e-7:
            poly(g,[a,m,z],c,w)
        else:
            ar,mr,zr=(x*x+y*y for x,y in (a,m,z))
            x0=(ar*(my-zy)+mr*(zy-ay)+zr*(ay-my))/denom
            y0=(ar*(zx-mx)+mr*(ax-zx)+zr*(mx-ax))/denom
            ang=lambda p: math.atan2(p[1]-y0,p[0]-x0)%(2*math.pi)
            s,t,u=map(ang,(a,m,z))
            cw=(t-s)%(2*math.pi)<(u-s)%(2*math.pi)
            spread=(u-s if cw else s-u)%(2*math.pi)
            size=fmt(math.hypot(ax-x0,ay-y0))
            tag(g,"path",d=f"M{fmt(ax)} {fmt(ay)} A{size} {size} 0 {int(spread>math.pi)} {int(cw)} {fmt(zx)} {fmt(zy)}",
                stroke=c,stroke_width=w,fill="none")
    elif k=="TEXT":
        label(g,b.get("value"),down(b),b.get("fontSize") or 8,b.get("color") or TEXT,
              b.get("align"),b.get("rotation") or 0,b.get("fontWeight") is True)
    else:
        return False
    return True


def table(g,b,fields):
    # The title-block drawing's cells can be exported without any editor rendering.
    x,y=down(b,"startX","startY")
    xx,yy=[x],[y]
    for w in b["colSizes"]:xx.append(xx[-1]+w)
    for h in b["rowSizes"]:yy.append(yy[-1]+h)
    for cell in b["tableCell"]:
        r,c=cell["rowIndex"],cell["columnIndex"]
        x1,x2=xx[c],xx[c+(cell.get("colSpan") or 1)]
        y1,y2=yy[r],yy[r+(cell.get("rowSpan") or 1)]
        box(g,(x1,y1),(x2,y2),FRAME,.65)
        s=cell.get("value")
        if isinstance(s,str) and s.startswith("="):
            s=re.sub(r"\{([^}]+)\}",lambda m: str(fields.get(m.group(1)) or ""),s[1:])
        label(g,s,((x1+x2)/2,(y1+y2)/2),8,TEXT,"CENTER_MIDDLE")


def component(g,body,atts,docs,skipped,*,fields):
    get=lambda name: atts.get(name,{}).get("value")
    ref,symbol,device=get("Designator"),get("Symbol"),get("Device")
    if symbol not in docs:
        skipped["missing symbol"]+=1
        return
    _, rows=docs[symbol]
    meta=next((b for k,_,b in rows if k=="META"),{})
    sym_name=str(meta.get("title") or "")
    form=meta.get("docType")==20 or sym_name.startswith("Drawing-Symbol")
    x,y=down(body)
    transform=f"translate({fmt(x)} {fmt(y)})"
    mirrored=bool(body.get('isMirror'))
    rotation=(body.get('rotation') or 0)%360
    if mirrored:
        transform+=" scale(-1 1)"
    if rotation:
        transform+=f" rotate({fmt(-rotation)})"
    laid=tag(g,"g",transform=transform,data_ref=ref)
    pins=attributes(rows)
    part=body.get("partId")
    def symbol_label(value,at,size,color,align,rot,bold=False):
        if not mirrored:
            label(laid,value,at,size,color,align,rot,bold)
            return
        # The component flips, but text stays readable and its alignment follows the pin.
        mid=orient(at,rotation,True)
        a=align or 'LEFT_BOTTOM'
        if a.startswith('LEFT'): a='RIGHT'+a[4:]
        elif a.startswith('RIGHT'): a='LEFT'+a[5:]
        label(g,value,plus((x,y),mid),size,color,a,-(rotation+rot)%360,bold)
    for shape_type,id_,b in rows:
        if shape_type in ("DOCHEAD","META","CANVAS","PART","ATTR","ELE_PLACEHOLDER") or (b.get("partId") and b["partId"]!=part):
            continue
        if shape_type=="PIN":
            if b.get("display",True) is False: continue
            a=down(b,"x","y")
            t=math.radians(-float(b.get("rotation") or 0))
            z=(a[0]+math.cos(t)*b["length"],a[1]+math.sin(t)*b["length"])
            poly(laid,[a,z],PIN,.95)
            for k2 in ("Pin Name","Pin Number"):
                at=pins[id_].get(k2,{})
                if at.get("valueVisible") and at.get("x") is not None and at.get("y") is not None:
                    symbol_label(at.get("value"),down(at),at.get("fontSize") or 6.4,PIN,
                                 at.get("align"),at.get("rotation") or 0)
        elif shape_type=="TABLE" and form:
            table(laid,b,{**fields,"Page Size":sym_name.rsplit("_",1)[-1]})
        elif shape_type=='TEXT' and mirrored:
            symbol_label(b.get('value'),down(b),b.get('fontSize') or 8,b.get('color') or TEXT,
                         b.get('align'),b.get('rotation') or 0,b.get('fontWeight') is True)
        elif not shape(laid,shape_type,b,FRAME if form else INK):
            skipped[shape_type]+=1
    if form:
        return
    dev_meta=next((b for k,_,b in docs.get(device,(None,[]))[1] if k=="META"),{})
    dev_props=dev_meta.get("attributes") or dev_meta.get("attrs") or dev_meta.get("property") or {}
    if not isinstance(dev_props,dict):
        dev_props={}
    for k2,a in atts.items():
        visible=a.get("valueVisible")
        if visible is None:
            # Native power flags inherit the name visibility from their symbol.
            visible=pins[part].get(k2,{}).get("valueVisible")
        if not visible or a.get("x") is None or a.get("y") is None:continue
        v=a.get("value")
        if k2=="Name" and (not v or v=="={Value}"):
            v=get("Value") or dev_props.get("Value") or dev_meta.get("title") or get("Global Net Name")
        if isinstance(v,str) and v[:1] not in ("=","{"):
            label(g,v,down(a),a.get("fontSize") or 8,TEXT,a.get("align"),a.get("rotation") or 0,
                  a.get("fontWeight") is True)


def viewbox(docs,rows,ats):
    # The fresh CLI path saves a real paper border, in either supported size.
    for k,_,b in rows:
        if k!="RECT":
            continue
        (x,y),(xx,yy)=down(b,"dotX1","dotY1"),down(b,"dotX2","dotY2")
        for w,h in ((1170,825),(1655,1170)):
            if (x,y,xx,yy)==(8,8-h,w-8,-8):
                return 0,-h,w,h,True
    for k,i,b in rows:
        if k!="COMPONENT":continue
        sym=ats[i].get("Symbol",{}).get("value")
        rr=docs.get(sym,(None,[]))[1]
        m=next((d for t,_,d in rr if t=="META"),{})
        paper={"Drawing-Symbol_A4":(1170,825),"Drawing-Symbol_A3":(1655,1170)}
        if m.get("title") in paper:
            w,h=paper[m["title"]]
            xx,yy=down(b)
            return xx-5, yy-h-5, w+10, h+10,True
        bb=next((d.get("BBOX") for t,id_,d in rr if t=="PART" and id_==b.get("partId")),None)
        if (m.get("docType")==20 or str(m.get("title")).startswith("Drawing-Symbol")) and bb:
            xx,yy=down(b)
            xs=sorted((bb[0]+xx,bb[2]+xx))
            ys=sorted((-bb[1]+yy,-bb[3]+yy))
            if xs[1]-xs[0]>800 and ys[1]-ys[0]>500:
                return xs[0]-12,ys[0]-12,xs[1]-xs[0]+24,ys[1]-ys[0]+24,True
    return 0,-1170,1655,1170,False


def render(p,name,source,out,page_no,page_count):
    docs=documents(p)
    rows=page_rows(docs)
    a=attributes(rows)
    omitted=Counter()
    boundaries=[]
    x,y,w,h,border=viewbox(docs,rows,a)
    svg=E.Element(f"{{{NS}}}svg",viewBox=" ".join(map(fmt,(x,y,w,h))),width=fmt(w),height=fmt(h),
                  **{"font-family":"Arial, Microsoft YaHei, sans-serif", "role":"img"})
    tag(svg,"title",f"{source} - {name}")
    tag(svg,"desc","Offline vector preview of saved EasyEDA Pro schematic records.")
    box(svg,(x,y),(x+w,y+h),"none",fill="#fff")
    if not border:
        box(svg,(x+9,y+9),(x+w-9,y+h-9),FRAME,.65)
    g=tag(svg,"g")
    ends=defaultdict(Counter)
    fields={"@Project Name":source,"@Page Name":name,
            "@Schematic Name":p.parent.name,"@Page No":page_no,"@Page Count":page_count}
    for k,i,b in rows:
        if k=="RECT":
            boundaries.append(b)
            shape(g,k,b,FRAME)
        elif k=="LINE":
            shape(g,k,b,WIRE)
            if b.get("lineGroup"):
                ends[b["lineGroup"]].update([down(b,"startX","startY"),down(b,"endX","endY")])
    for group in ends.values():
        for (xx,yy),degree in group.items():
            if degree>=3:
                tag(g,"circle",cx=xx,cy=yy,r=1.8,fill=WIRE)
    for k,i,b in rows:
        if k=="COMPONENT":
            component(g,b,a[i],docs,omitted,fields=fields)
        elif k=="TEXT":
            shape(g,k,b,TEXT)
        elif k=="ATTR" and b.get("key")=="NET" and b.get("valueVisible") and None not in (b.get("x"),b.get("y")):
            px,py=down(b)
            label(g,b.get("value"),(px,py-2),b.get("fontSize") or 8,"#1d4e9b",
                  b.get("align") or "CENTER_BOTTOM",b.get("rotation") or 0)
        elif k=="ATTR" and b.get("key")=="NO_CONNECT" and b.get("value") in ("yes", True):
            xx,yy=down(b)
            poly(g,[(xx-3,yy-3),(xx+3,yy+3)],INK)
            poly(g,[(xx-3,yy+3),(xx+3,yy-3)],INK)
        elif k not in ("DOCHEAD","META","CANVAS","ATTR","LINE","RECT","WIRE","ELE_PLACEHOLDER"):
            omitted[k]+=1
    E.ElementTree(svg).write(out,encoding="utf-8",xml_declaration=True)
    E.parse(out)
    return {"title":name,"file":out.name,"omitted":dict(omitted),
            "wires":sum(k=="WIRE" for k,_,_ in rows),"frames":len(boundaries)}


def net_intervals(file):
    r=page_rows(documents(file))
    a=attributes(r)
    axis=defaultdict(list)
    for t,i,b in r:
        if t!="LINE" or not b.get("lineGroup"): continue
        net=a[b["lineGroup"]].get("NET",{}).get("value")
        if not net: continue
        (x,y),(xx,yy)=down(b,"startX","startY"),down(b,"endX","endY")
        if y==yy: axis[(net.casefold(),"h",y)].append(tuple(sorted((x,xx))))
        elif x==xx:axis[(net.casefold(),"v",x)].append(tuple(sorted((y,yy))))
    for k,values in axis.items():
        merged=[]
        for lo,hi in sorted(values):
            if merged and lo<=merged[-1][1]: merged[-1]=(merged[-1][0],max(hi,merged[-1][1]))
            else: merged.append((lo,hi))
        axis[k]=merged
    return dict(axis)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("project",type=Path)
    p.add_argument("--schematic",help="选择原理图名称或 UUID")
    p.add_argument("--baseline-schematic",help="选择参考工程的原理图，默认沿用 --schematic")
    p.add_argument("--baseline",type=Path)
    p.add_argument("--out",type=Path,required=True)
    q=p.parse_args()
    if q.baseline_schematic and not q.baseline:p.error("--baseline-schematic requires --baseline")
    out=q.out
    out.mkdir(parents=True,exist_ok=True)
    t=time.perf_counter()
    index=project_index(q.project)
    result=[]
    before=pages(project_index(q.baseline),q.baseline_schematic or q.schematic) if q.baseline else []
    lookup={n:(i,f) for n,i,f in before}
    actual=pages(index,q.schematic)
    for n,(_,_,f) in enumerate(actual,1):
        r=render(f,f.stem,index.stem,out/f"cli-{n:02}.svg",n,len(actual))
        if f.stem in lookup:
            path=lookup[f.stem][1]
            r["baseline"]=render(path,f.stem,"EasyEdaTool",out/f"reference-{n:02}.svg",n,len(before))
            r["wire_coverage_equal_ignoring_case"]=net_intervals(path)==net_intervals(f)
        result.append(r)
    report={"seconds":round(time.perf_counter()-t,3),"pages":result}
    if q.schematic:report["schematic"]=q.schematic
    json_write(out/"svg-report.json",report)
    heading="原理图分页对照" if q.baseline else "原理图离线预览"
    html=f'<!doctype html><meta charset="utf-8"><title>{heading}</title>'
    html+='<style>body{margin:24px;font:15px system-ui;background:#edf1f7;color:#172a42} .pair{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(380px,1fr));} figure{margin:0;background:white;border:1px solid #b6c3d2;padding:10px} svg{display:block;width:100%;height:auto} h2{margin-top:34px} a{color:#234e81}</style>'
    html+=f'<h1>{heading} · {escape(index.stem)}</h1><p>Python 读取实际保存的工程离线生成。点击页码跳转，点击 SVG 可打开独立矢量图。</p>'
    html+='<nav>'+''.join(f' <a href="#page-{n}">{escape(r["title"])}</a>' for n,r in enumerate(result,1))+'</nav>'
    for n,r in enumerate(result,1):
        html+=f"<h2 id='page-{n}'>{escape(r['title'])}</h2><div class=pair>"
        for version,name in ((r.get("baseline"),"EasyEdaTool 参考"),(r,"嘉立创 CLI 保存的图纸")):
            if version:
                f=escape(version["file"],quote=True)
                svg=(out/version["file"]).read_text(encoding="utf-8").split("?>",1)[-1]
                html+=f'<figure><figcaption>{name} · <a href="{f}">SVG</a></figcaption>{svg}</figure>'
        html+="</div>"
    (out/"index.html").write_text(html,encoding="utf-8")
    print(f"{len(result)} sheets, {report['seconds']}s: {out/'index.html'}")


if __name__=="__main__":
    main()

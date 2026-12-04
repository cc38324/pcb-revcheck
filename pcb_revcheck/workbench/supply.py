"""Read-only exact-code LCSC lookups and review-only replacement candidates."""

import csv
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..factory.evidence import demand
from .common import digest, read_data


CODE = re.compile(r"C[1-9][0-9]{0,10}\Z")
PAGE = "https://www.lcsc.com/product-detail/{}.html"
MAX = 5_000_000
FIELDS = ("mpn","manufacturer","package")


class _Scripts(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.active=None
        self.product=[]
        self.next=[]

    def handle_starttag(self,tag,attrs):
        if tag == "script":
            a=dict(attrs)
            if a.get("type") == "application/ld+json":
                self.active=self.product
            elif a.get("id") == "__NEXT_DATA__":
                self.active=self.next

    def handle_endtag(self,tag):
        if tag == "script":
            self.active=None

    def handle_data(self,data):
        if self.active is not None:
            try:
                self.active.append(json.loads(data))
            except json.JSONDecodeError:
                return


class _LCSCOnly(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        target=urlsplit(newurl)
        if target.netloc not in {"www.lcsc.com","lcsc.com"} or target.scheme!="https":
            raise ValueError("供应站重定向到未声明域名")
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def parse_page(html,code):
    parser=_Scripts()
    parser.feed(html)
    products=[p for p in parser.product if isinstance(p,dict) and p.get("@type")=="Product" and p.get("sku")==code]
    if len(products)!=1:
        return {"identity":None,"stock_qty":None,"reason":"公开页未返回唯一的精确 SKU 证据"}
    p=products[0]
    b=p.get("brand")
    package=[x.get("value") for x in p.get("additionalProperty",[]) if isinstance(x,dict)
             and x.get("name")=="Package"]
    identity={"mpn":p.get("mpn"),"manufacturer":b.get("name") if isinstance(b,dict) else b,
              "package":package[0] if len(package)==1 else None}
    qty=None
    for obj in parser.next if len(parser.next)==1 else ():
        if not isinstance(obj,dict):
            continue
        x=obj.get("props",{}).get("pageProps",{}).get("webData",{})
        if isinstance(x,dict) and x.get("productCode")==code and x.get("productModel")==identity["mpn"] \
                and type(x.get("stockNumber")) is int and x["stockNumber"]>=0:
            qty=x["stockNumber"]
    return {"identity":identity,"stock_qty":qty,
            "reason":None if qty is not None else "匹配详情页但没有可验证的库存数量"}


def _offer(code,snapshots):
    page=PAGE.format(code)
    mode="public_retail_page" if snapshots is None else "offline_snapshot"
    entry={"code":code,"url":page,"source":mode,"retrieved_at_utc":None}
    try:
        if snapshots is None:
            req=Request(page,headers={"User-Agent":"Mozilla/5.0 (compatible; pcb-revcheck-readonly/1.0)",
                                      "Accept":"text/html"})
            with build_opener(_LCSCOnly).open(req,timeout=15) as resp:
                body=resp.read(MAX+1)
            entry["retrieved_at_utc"]=datetime.now(timezone.utc).isoformat(timespec="seconds")
        else:
            path=snapshots/f"{code}.html"
            with path.open("rb") as f:
                body=f.read(MAX+1)
            entry["snapshot_sha256"]=digest(path) if len(body)<=MAX else None
        demand(0<len(body)<=MAX,"页面太大或为空")
        entry.update(parse_page(body.decode("utf-8",errors="replace"),code))
    except (OSError,URLError,ValueError,AttributeError,TypeError) as e:
        entry.update(identity=None,stock_qty=None,reason=f"库存未知，{e}")
    return entry


def _norm(s):
    return "".join(s.casefold().split()) if isinstance(s,str) else None


def _identity(expected,actual):
    if not actual or not expected:
        return "unverified"
    if any(_norm(actual.get(k)) and _norm(actual.get(k))!=_norm(v) for k,v in expected.items()):
        return "mismatch"
    if not all(_norm(actual.get(k)) for k in expected):
        return "unverified"
    return "matched" if all(_norm(expected.get(k)) for k in FIELDS) else "partial"


def from_bom(bom,boards):
    demand(type(boards) is int and boards>0,"板数量必须为正整数")
    with bom.open(encoding="utf-8-sig",newline="") as f:
        reader=csv.DictReader(f)
        demand(set(reader.fieldnames or []) >= {"Quantity","Designator","Supplier Part"},
               "使用 EasyEdaTool 输出的 BOM，须含 Quantity、Designator、Supplier Part")
        lines=[]
        for r in reader:
            ref=(r["Designator"] or "").strip()
            count=int(r["Quantity"])
            code=(r["Supplier Part"] or "").strip()
            supplier=(r.get("Supplier") or "").strip().casefold()
            expected={k:r[key].strip() for k,key in (("mpn","Manufacturer Part"),("manufacturer","Manufacturer"),
                                                     ("package","Supplier Footprint")) if r.get(key,"").strip()}
            lines.append({"ref":ref,"code":code if CODE.fullmatch(code) and supplier in ("","lcsc","立创商城","立创") else None,
                          "required":count*boards,"identity":expected})
    return {"schema":1,"source_bom_sha256":digest(bom),"boards":boards,"lines":lines}


def check_supply(spec_file=None, *, bom=None, boards=1, snapshots=None):
    spec=from_bom(bom,boards) if bom is not None else read_data(spec_file)
    lines=spec["lines"]
    demand(spec.get("schema")==1 and isinstance(lines,list) and 1<=len(lines)<=250,"供货清单须有 1–250 个 BOM 行")
    codes=set()
    refs=set()
    for row in lines:
        code=row.get("code")
        ref=row["ref"]
        expected=row.get("identity",{})
        alternatives=row.get("alternatives",[])
        demand(isinstance(ref,str) and ref.strip() and ref not in refs and type(row.get("required")) is int
               and row["required"]>0,"供货行位号组无效、重复或数量无效")
        demand(isinstance(expected,dict) and set(expected)<=set(FIELDS)
               and all(isinstance(x,str) and x.strip() for x in expected.values()), f"{ref} 的料号证据无效")
        demand(code is None or isinstance(code,str) and CODE.fullmatch(code), f"{ref} 的立创 C 编号无效")
        demand(isinstance(alternatives,list) and all(isinstance(a,str) and CODE.fullmatch(a) and a!=code for a in alternatives)
               and len(set(alternatives))==len(alternatives),f"{ref} 的替代候选有无效或重复料号")
        if code is not None:
            codes.add(code)
        codes.update(alternatives)
        refs.add(ref)
    demand(len(codes)<=75,"一次最多拉取 75 个料号，可分批查询")
    fetched={code:_offer(code,snapshots) for code in sorted(codes)}
    requested={}
    for row in lines:
        if row.get("code"):
            requested[row["code"]]=requested.get(row["code"],0)+row["required"]
    result=[]
    for row in lines:
        code=row.get("code")
        primary=fetched.get(code,{})
        q=primary.get("stock_qty")
        same=_identity(row.get("identity"),primary.get("identity"))
        status="missing_code" if not code else "identity_mismatch" if same=="mismatch" else \
            "unknown" if q is None else "short" if q<requested[code] else "available_snapshot"
        alternatives=[{"code":c,"stock_qty":fetched[c]["stock_qty"],"identity_comparison":
                       _identity(row.get("identity"),fetched[c]["identity"]),"requires_review":True}
                      for c in row.get("alternatives",[])]
        result.append({"ref":row["ref"],"code":code,"required":row["required"],"total_for_code":requested.get(code),
                       "status":status,"identity_comparison":same,"alternatives":alternatives})
    return {"schema":1,"scope":"LCSC public retail only; not SMT allocation or substitute approval",
            "source_bom_sha256":spec.get("source_bom_sha256"),"snapshots_only":snapshots is not None,
            "lines":result,"offers":fetched,
            "ok":all(x["status"]=="available_snapshot" and x["identity_comparison"]=="matched" for x in result)}

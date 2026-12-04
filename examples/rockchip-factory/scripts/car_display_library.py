"""Native symbols for the Rockchip sample schematics, no guessed pads."""

from hashlib import sha256
import json


def ident(*tags):
    return sha256(json.dumps(("RK3588-CarDisplay",*tags),ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def _doc(kind,uid,title,meta,extra):
    head={"docType":kind,"client":uid,"uuid":uid,"version":"1796342400000","updateTime":1796342400000,
          "editVersion":"4.1.69","user":{}}
    return {"type":kind,"rows":[["DOCHEAD","",head],["META","META",{"title":title,**meta}],*extra]}


def _attr(parent,key,value,unit,x=None,y=None,visible=False,align="LEFT_BOTTOM",size=None):
    return ["ATTR",ident(parent,key),
            {"partId":unit,"parentId":parent,"key":key,"value":value,"keyVisible":False,
             "valueVisible":visible,"x":x,"y":y,"align":align,"rotation":0,"color":None,"fillColor":None,
             "fontSize":size,"fontFamily":None,"fontWeight":False,"underline":False,"italic":False,
             "groupId":"","locked":False,"zIndex":1,"yAxisDirection":"up","version":"2.0"}]


def _pin(unit,number,name,typ,side,x,y,length,show):
    rot=0 if side=="L" else 180
    sign=1 if side=="L" else -1
    pid=ident(unit,number,"pin")
    return [["PIN",pid,{"partId":unit,"groupId":"","locked":False,"zIndex":1,"display":True,
                        "x":x,"y":y,"length":length,"rotation":rot,"color":None,"pinShape":"NONE",
                        "yAxisDirection":"up"}],
            _attr(pid,"Pin Name",name,unit,x+sign*(length+4),y,show,
                  "LEFT_MIDDLE" if sign==1 else "RIGHT_MIDDLE",6.2),
            _attr(pid,"Pin Number",number,unit,x+sign*length/2,y+2,show,"CENTER_BOTTOM",6.1),
            _attr(pid,"Pin Type",typ,unit)]


def _ink(kind,unit,idx,body):
    return [kind,ident(unit,kind,idx),{"partId":unit,"groupId":"","locked":False,"zIndex":1,
                     "rotation":0,"strokeColor":None,"strokeStyle":None,"strokeWidth":None,
                     "yAxisDirection":"up",**body}]


def _stroke(unit,idx,coords):
    # LINE records here are interpreted as wire segments by the client.
    # Use the same non-electrical POLY form as its native capacitor symbol.
    return _ink("POLY",unit,idx,{"points":[{"x":x,"y":y} for x,y in coords],
                                "closed":False,"fillColor":None,"fillStyle":None})


def _rect(unit,w,h):
    return _ink("RECT",unit,0,{"dotX1":-w,"dotY1":h,"dotX2":w,"dotY2":-h,
                              "radiusX":0,"radiusY":0,"fillStyle":None,"fillColor":None})


def _small(unit,kind):
    if kind in ("resistor","inductor","fuse"):
        strokes=[]
        if kind=="inductor":
            for i,x in enumerate((-10,-5,0,5)):
                strokes.append(_ink("ARC",unit,i,{"startX":x,"startY":0,"referX":x+2.5,"referY":4,
                                                  "endX":x+5,"endY":0}))
        else:
            strokes.append(_rect(unit,10,4))
            if kind=="fuse":
                strokes.append(_stroke(unit,0,((-10,0),(10,0))))
        neck=10
    elif kind=="cap":
        strokes=[_stroke(unit,i,seg) for i,seg in enumerate([
                 ((-3,-7),(-3,7)),((3,-7),(3,7)),((-10,0),(-3,0)),((3,0),(10,0))])]
        neck=10
    elif kind in ("diode","led","tvs"):
        # A = 2 at left, K = 1 at right. Do not mirror the logical pin mapping.
        strokes=[_stroke(unit,i,seg) for i,seg in enumerate([
                 ((-7,-6),(-7,6)),((-7,6),(7,0)),((7,0),(-7,-6)),((7,-6),(7,6)),((-10,0),(-7,0)),((7,0),(10,0))])]
        if kind=="led":
            for n,x in enumerate((-6,0),20):
                strokes.extend([_stroke(unit,n,((x,7),(x+5,12))),
                                _stroke(unit,n+10,((x+2,12),(x+5,12)))])
        if kind=="tvs":
            strokes.extend([_stroke(unit,20,((5,6),(7,6))),_stroke(unit,21,((7,-6),(9,-6)))])
        neck=10
    elif kind=="key":
        strokes=[_stroke(unit,i,seg) for i,seg in enumerate([
                 ((-10,0),(-6,0)),((6,0),(10,0)),((-6,2),(6,2)),((0,2),(0,8)),
                 ((-4,8),(4,8)),((-6,-1),(-6,1)),((6,-1),(6,1))])]
        neck=10
    else:
        raise ValueError(kind)
    return neck,12,strokes


def add_device(docs,tag,mpn,units,*,kind=None,package=None,pitch=14,
               description="Carrier design draft. Confirm land pattern against exact order code."):
    """units: ordered map short name -> [(pad, pin name, pin type, side)]."""
    si,di=ident(tag,"symbol"),ident(tag,"device")
    data=[]
    bindings=[]
    seen=set()
    for label,pins in units.items():
        unit=f"{tag}.{label}"
        if kind:
            w,h,shapes=_small(unit,kind)
        else:
            maxchars=max(len(row[1]) for row in pins)
            both={row[3] for row in pins}=={"L","R"}
            w=max(30,min(180,5*((maxchars*(2 if both else 1)+8)//2)))
            per_side=max(sum(c==s for _,_,_,c in pins) for s in ("L","R"))
            h=max(12,9+pitch*(per_side-1)//2)
            shapes=[_rect(unit,w,h)]
        data.append(["PART",unit,{"BBOX":[-w,h,w,-h],"title":unit}])
        data.extend(shapes)
        for s in ("L","R"):
            ps=[row for row in pins if row[3]==s]
            for idx,(p,name,typ,_) in enumerate(ps):
                if p in seen:
                    raise ValueError(f"{tag}: pad {p} in two units")
                seen.add(p)
                y=0 if kind else ((len(ps)-1)*pitch//2-pitch*idx)
                data.extend(_pin(unit,p,name,typ,s,(-1 if s=="L" else 1)*(w+12),y,12,not kind))
        bindings.append({"device":di,"symbol":si,"unit":unit})
    docs[si]=_doc("SYMBOL",si,mpn,{"description":"Schematic-only reviewed pin definition","tags":[],"docType":2,"source":""},
                  [["CANVAS","CANVAS",{"originX":0,"originY":0,"yAxisDirection":"up"}],*data])
    ref=tag.split("_",1)[0].rstrip("0123456789")
    docattrs={"Symbol":si,"Manufacturer Part":mpn,"Name":mpn,"Designator":ref+"?",
              "Description":description}
    if package:
        docattrs["Package"]=package
    docs[di]=_doc("DEVICE",di,mpn,{"tags":[],"source":"","images":[],"attributes":docattrs},[])
    return bindings

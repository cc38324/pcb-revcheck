"""Compact power panels for the RK3588 schematic. No source drawing coordinates."""

from cells import Cell, oriented, pin_key, route, stub
from geometry import move_unit, move_wire, round_up
from layout import audit_routes, describe


def arrange_pmic_detail(page, parts, catalog):
    """P05 contains reviewed supply, sense and bias circuits, never unplaced residue."""
    actual = {u["ref"]: u for b in page["blocks"] for u in b["units"]}
    option = {"label_size":7, "grid":5, "clearance":10, "stub":28}
    cache = {}

    def measure(u, angle):
        ref = u["ref"]
        key = ref, angle
        if key not in cache:
            part = parts[ref]
            binding, = part["units"]
            cache[key] = describe(part,binding,catalog,option,rotation=angle)
        return cache[key]

    def put(ref, pin, face, at):
        unit, _, _ = oriented(actual[ref],pin,face,measure)
        return move_unit(unit,at)

    def end(unit, pin):
        return unit, next(p for p in unit["pins"] if p["pin"] == pin)

    def line(net, terminals, pieces, *, label=None, flag=None):
        if {p["net"] for _,p in terminals} != {net}:
            raise ValueError(f"PMIC rail {net}: requested pins are not on that network")
        w=route(net,[pin_key(u,p) for u,p in terminals],pieces,label=label)
        if flag:
            kind,pos=flag
            w['flag']={'kind':kind,'at':pos}
        return w

    def bar(net, terminals, y, *, left=None, label=None, flag=None, link=None):
        sites={p['at'][0] for _,p in terminals}
        if left is not None:sites.add(left)
        if link is not None:
            sites.add(link[1]['at'][0])
        row=[(x,y) for x in sorted(sites)]
        branches=[[p['at'],(p['at'][0],y)] for _,p in terminals]
        if link is not None:
            if link[1]['at'][1]!=y:
                raise ValueError('Inline element endpoint misses the bus')
            terminals=[*terminals,link]
        return line(net,terminals,[row,*branches],label=label,flag=flag)

    def vertical(ref, pin, at):
        return put(ref,pin,(0,-1),at)

    def next_x(u, prior_x):
        return max(prior_x+70,round_up(u['ink'][2]+20,5))

    def bank(net, refs, note=None):
        devices=[]
        x=0
        for ref in refs:
            unit=vertical(ref,"1",(x,0))
            devices.append(unit)
            x=next_x(unit,x)
        top=(min(x for x,y in (end(u,"1")[1]['at'] for u in devices))-25,-34)
        right=max(end(u,"2")[1]['at'][0] for u in devices)
        g=(right,34)
        return Cell(devices,[bar(net,[end(u,"1") for u in devices],top[1],left=top[0],flag=("Power",top)),
                             bar("GND",[end(u,"2") for u in devices],g[1],flag=("Ground",g))],"decoupling"), note

    def sense(net, r,c,l=None):
        # Rockchip uses the same logical rail name at the source and the
        # load's Kelvin pickup. They must stay separate physical branches
        # on the sheet, even though the JLCEDA netlist resolves one name.
        resistor=vertical(r,"1",(0,0))
        cap=vertical(c,"1",(next_x(resistor,0),0))
        parts=[resistor,cap]
        upper=-35
        below=35
        lead=None
        w=[]
        if l is not None:
            coil=put(l,"1",(-1,0),(-75,upper))
            parts.insert(0,coil)
            w.append(stub(*end(coil,"1")))
            lead=end(coil,"2")
        w.append(bar(net,[end(resistor,"1"),end(cap,"1")],upper,left=-24 if not lead else None,
                     label=(cap['at'][0]/2,upper),link=lead))
        w.append(bar(net,[end(resistor,"2"),end(cap,"2")],below,left=-24,
                     label=(cap['at'][0]/2,below)))
        return Cell(parts,w,"kelvin-sense"), None

    def option_mux():
        a=put('R2210','1',(-1,0),(10,-33))
        b=put('R2211','1',(-1,0),(10,33))
        taps=[end(a,"1"),end(b,"1")]
        pt1=taps[0][1]['at']
        pt2=taps[1][1]['at']
        x=pt1[0]-35
        flag=(x,pt1[1]-24)
        return Cell([a,b],[line("VCC1V8_PMU_DDR_S3",taps,
              [[flag,(x,pt1[1]),(x,pt2[1])],[(x,pt1[1]),pt1],[(x,pt2[1]),pt2]],flag=("Power",flag)),
              stub(*end(a,"2")),stub(*end(b,"2"))],"supply-select"),"DDR/PMU 1.8 V"

    def vertical_chain(net_top, ref_top, up, ref_bottom, down, net_join):
        a=vertical(ref_top,up,(0,-30))
        b=vertical(ref_bottom,down,(0,34))
        lo=lambda ref,pin:end(ref,"2" if pin=="1" else "1")
        t=end(a,up)
        mid_a=lo(a,up)
        mid_b=end(b,down)
        bot=lo(b,down)
        x,y=t[1]["at"]
        flag=(x,y-10)
        xp,yp=bot[1]["at"]
        g=(xp,yp+10)
        m1,m2=mid_a[1]["at"],mid_b[1]["at"]
        h=(m1[1]+m2[1])/2
        w=line(net_join,[mid_a,mid_b],[[m1,(m1[0],h),m2],[(m1[0],h),(m1[0]+95,h)]],label=(50,h))
        return Cell([a,b],[line(net_top,[t],[[t[1]['at'],flag]],flag=("Power",flag)),
                            w,line("GND",[bot],[[bot[1]['at'],g]],flag=("Ground",g))],"bias")

    protection=(vertical_chain("VCC4V0_SYS","C2261","1","D2200","2","N17716140"),"VDC 采样（接 P03 R2216）")
    enable=(vertical_chain("VCC_3V3_S3","R2302","1","R2303","1","BIG/NPU_EN"),"RK860 共用使能")
    fb=put("FB2300","1",(-1,0),(0,-52))
    fbc=vertical("C2316","1",(65,0))
    load=Cell([fb,fbc],[stub(*end(fb,"1")),
                       bar("VDD_CPU_BIG1_MEM_S0",[end(fbc,"1")],-52,link=end(fb,"2"),
                           label=(50,-52)),
                       bar("GND",[end(fbc,"2")],52,flag=("Ground",(65,52)))],"filter"),"BIG1 内存电源滤波"

    ldo=[
        ("VCC_1V8_S0",["C2254"]),("VDDA_1V2_S0",["C2255"]),("VCC_1V8_S3_PLDO6",["C2256"]),
        ("VDD_0V75_S3",["C2262"]),("VDDA_DDR_PLL_S0",["C2264"]),("VDDA_0V75_S0",["C2267"]),
        ("VDDA_0V85_S0",["C2269"]),("VDD_0V75_S0",["C2271"]),
    ]
    rk806=[
        sense("VDD_GPU_S0","R2201","C2206","L2201"),sense("VDD_DDR_S0","R2200","C2205"),
        sense("VDD_CPU_LIT_S0","R2203","C2217"),sense("VDD_LOG_S0","R2206","C2228"),
        sense("VDD_VDENC_S0","R2209","C2239"),
    ]
    rk860=[
        sense("VDD_CPU_BIG0_S0","R2300","C2304"),sense("VDD_CPU_BIG1_S0","R2301","C2310"),
        sense("VDD_NPU_S0","R2306","C2323"),
    ]
    groups=[
        ("pmic-input","RK806-1 4 V 输入去耦（P03）",[
            bank("VCC4V0_SYS",["C2200","C2201","C2210","C2212","C2222","C2223"]),
            bank("VCC4V0_SYS",["C2234","C2235","C2244","C2245","C2258","C2260"]),
        ]),
        ("control","钳位、使能与供电滤波",[protection,enable,load]),
        ("discrete-input","外部降压 4 V 输入（P04）",[
            bank("VCC4V0_SYS",["C2300","C2301"],"U2300 / BIG0"),
            bank("VCC4V0_SYS",["C2302","C2303"],"U2301 / BIG1"),
            bank("VCC4V0_SYS",["C2317","C2318"],"U2303 / NPU"),
            bank("VCC4V0_SYS",["C2319"],"U2302 / NLDO"),
        ]),
        ("discrete-sense","RK860 负载端回采（P04）",rk860),
        ("rails","RK806-1 LDO 与 DDR 电源旁路（P03）",[
            bank("VCC_2V0_PLDO_S3",["C2249","C2250","C2252"]),
            bank("VDDQ_DDR_CK_S0",["C2224","C2225","C2226"]),
            *[bank(n,r) for n,r in ldo], option_mux(),
        ]),
        ("pmic-sense","RK806-1 负载端回采（P03）",rk806),
    ]

    selected=[u["ref"] for _,_,tiles in groups for c,_ in tiles for u in c.units]
    if len(set(selected))!=len(selected) or set(selected)!=set(actual):
        raise ValueError(f"P05 has unassigned or repeated power parts: {sorted(set(actual)^set(selected))}")
    return pack(page,groups)


def pack(page, groups):
    """Draw the panels left-to-right in reading order, wrapping complete tiles."""
    margin=28
    max_width=page['width']-2*margin
    x=y=margin
    row_h=0
    blocks=[]
    wires=[]
    for key,title,tiles in groups:
        small=[]
        a=12
        b=33
        tall=0
        used=0
        for tile,caption in tiles:
            box=tile.box
            overhead=16 if caption else 0
            w,h=round_up(box.w,5),round_up(box.h,5)
            if a+w>max_width-12:
                a=12
                b+=tall+13
                tall=0
            small.append((tile,box,caption,a,b+overhead))
            a+=w+13
            tall=max(tall,h+overhead)
            used=max(used,a)
        w=max(250,used)
        h=b+tall+12
        if x+w>page['width']-margin:
            x=margin
            y+=row_h+14
            row_h=0
        if y+h>page['height']-110:
            raise ValueError(f"{title} cannot fit P05 without scattering")
        block={"group":key,"title":title,"frame":[x,y,x+w,y+h],
               "units":[],"circuits":[],"captions":[]}
        for tile,box,caption,a,b in small:
            loc=(x+a-box.x,y+b-box.y)
            block["units"].extend(move_unit(u,loc) for u in tile.units)
            block["circuits"].append({"type":tile.mode,"instances":tuple(u["id"] for u in tile.units)})
            wires.extend(move_wire(w,loc) for w in tile.wires)
            if caption:
                block["captions"].append({"x":x+a,"y":y+b-7,"text":caption,"size":8})
        blocks.append(block)
        x+=w+14
        row_h=max(row_h,h)
    expected={(tuple(pin),w["net"]) for w in page["wires"] for pin in w["pin_ids"]}
    actual={(tuple(pin),w["net"]) for w in wires for pin in w["pin_ids"]}
    if expected!=actual or len(actual)!=sum(len(w["pin_ids"]) for w in wires):
        raise ValueError("P05 pin/net assignment changed while arranging the power circuits")
    page={**page,"blocks":blocks,"wires":wires,
          "local_wires":sum(len(w["pin_ids"])>1 for w in wires),
          "visible_labels":sum(w["label"] is not None for w in wires),
          "power_flags":sum("flag" in w for w in wires)}
    audit_routes(page)
    return page

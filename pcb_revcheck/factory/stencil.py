"""Window an exposed pad while keeping its copper and the lead apertures intact."""

from dataclasses import asdict, dataclass
from math import hypot

from ..geometry import MILS, eda_paths, extent, number
from .evidence import demand


@dataclass(frozen=True, slots=True)
class Window:
    x: float
    y: float
    width: float
    height: float

    def bounds(self):
        return (self.x-self.width/2, self.y-self.height/2, self.x+self.width/2, self.y+self.height/2)

    def path(self):
        x, y, r, t = (round(v/MILS, 6) for v in self.bounds())
        return [[x,y,"L",r,y,r,t,x,t,x,y]]


def windows(width, height, spec):
    cols, rows = (spec[k] for k in ("columns", "rows"))
    demand(type(cols) is int and type(rows) is int and 1 <= cols <= 12 and 1 <= rows <= 12 and rows * cols > 1,
           "钢网分窗的行列必须是合理的多个窗口")
    w,h,web,foil,margin,lo,hi,ratio_min = (
        number(spec[k], k) for k in ("window_x_mm","window_y_mm","web_mm","foil_mm","margin_mm",
                                     "coverage_min","coverage_max","area_ratio_min")
    )
    demand(min(w,h,web,foil,ratio_min) > 0 and margin >= 0 and 0 < lo <= hi < 1, "钢网窗口参数无效")
    demand(cols*w + (cols-1)*web + margin*2 <= width + 1e-9
           and rows*h + (rows-1)*web + margin*2 <= height + 1e-9,
           "钢网窗口或边缘余量超出暴露铜盘")
    coverage = cols*rows*w*h/(width*height)
    ratio = w*h/(2*(w+h)*foil)
    demand(lo <= coverage <= hi, "钢网开口覆盖率超出当前工艺输入范围")
    demand(ratio >= ratio_min, "钢网单窗面积比不足")
    demand(spec.get("process_status") == "trial", "此生成器只输出待工厂确认的钢网草稿")
    plan = [Window((c-(cols-1)/2)*(w+web),(r-(rows-1)/2)*(h+web),w,h)
            for r in range(rows) for c in range(cols)]
    for item in spec.get("via_keepouts_mm", []):
        x,y,r = (number(v,"钢网避让") for v in item)
        demand(r>0, "过孔避让半径必须大于零")
        for a in plan:
            x0,y0,x1,y1=a.bounds()
            distance = hypot(max(x0-x,x-x1,0),max(y0-y,y-y1,0))
            demand(distance > r+1e-9, "钢网开窗与过孔避让相交")
    return plan, {"windows":[asdict(p) for p in plan], "coverage":coverage, "area_ratio":ratio,
                  "web_mm": web, "foil_mm": foil, "copper_mm":[width,height], "status":"trial",
                  "via_keepouts_checked":len(spec.get("via_keepouts_mm", []))}


def native_bounds(body):
    rings = eda_paths(body["path"])
    demand(len(rings) == 1 and len(rings[0]) >= 4, "未能识别原生钢网开口路径")
    return extent(rings[0])


def verify_windows(items, plan, ctx):
    observed = sorted(native_bounds(b) for b in items)
    expected = sorted(a.bounds() for a in plan)
    demand(len(observed)==len(expected) and
           all(abs(x-y)<0.00005 for a,b in zip(observed,expected) for x,y in zip(a,b)),
           f"{ctx} 的钢网分窗读回不一致")

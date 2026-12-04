"""Reviewed carrier connectivity for the FriendlyELEC CM3588 2309 module."""
import csv
from collections import Counter
from itertools import islice
from pathlib import Path

from car_display_library import add_device


PROJECT = "RK3588-CarDisplay"
TITLE = "RK3588 车机屏幕开发板"
SAMPLE = Path(__file__).resolve().parents[1]
PIN_TABLE = SAMPLE/"library"/"car-display"/"cm3588-connectors.tsv"
MPN = "DF40HC(3.0)-100DS-0.4V(51)"

# Physical module pins, not RK3588 BGA balls. Each tuple retains the exact name on
# the locked PDF as a guard before an intentional board-level alias is applied.
ACTIVE = {
  1: {
    "PWR": [(n,"VDD_DCIN","VCC_12V_SOM") for n in range(1,11)] +
           [(11,"GND","GND"),(12,"GND","GND"),(13,"GND","GND"),(19,"PMIC_EXT_EN_OUT","PMIC_EN_4V")],
    "DBG": [(16,"RESET_L","SOM_RESET_N"),(17,"PWRON_L","SOM_PWRKEY_N"),
            (20,"UART2_TX_M0_DEBUG","UART2_TX"),(22,"UART2_RX_M0_DEBUG","UART2_RX"),(24,"GND","GND")],
  },
  2: {
    "DSI": [(23,"MIPI_DPHY0_TX_D3P","DSI_D3_P"),(25,"MIPI_DPHY0_TX_D3N","DSI_D3_N"),
            (29,"MIPI_DPHY0_TX_D2P","DSI_D2_P"),(31,"MIPI_DPHY0_TX_D2N","DSI_D2_N"),
            (35,"MIPI_DPHY0_TX_CLKP","DSI_CLK_P"),(37,"MIPI_DPHY0_TX_CLKN","DSI_CLK_N"),
            (41,"MIPI_DPHY0_TX_D1P","DSI_D1_P"),(43,"MIPI_DPHY0_TX_D1N","DSI_D1_N"),
            (47,"MIPI_DPHY0_TX_D0P","DSI_D0_P"),(49,"MIPI_DPHY0_TX_D0N","DSI_D0_N"),
            (21,"GND","GND"),(22,"GND","GND"),(27,"GND","GND"),(28,"GND","GND"),
            (33,"GND","GND"),(34,"GND","GND"),(39,"GND","GND"),(40,"GND","GND"),
            (45,"GND","GND"),(46,"GND","GND"),(51,"GND","GND"),(52,"GND","GND")],
  },
  3: {
    "HDMI": [(95,"HDMITX0_HPDIN_M0","HDMI_HPD_3V3")],
    "USB": [(81,"GPIO1_A4","USB2_PWR_EN")],
    "PANEL": [(87,"GPIO3_C0","TP_INT_N"),(89,"GPIO3_C1","TP_RST_N")],
    "CAR": [(66,"GPIO0_D4","CAN2_RX"),(68,"GPIO0_D5","CAN2_TX"),(91,"GPIO3_C2","ACC_SENSE_N")],
  },
  4: {
    "HDMI": [(33,"HDMI0_TX2P_PORT","TMDS_D2_P"),(35,"HDMI0_TX2N_PORT","TMDS_D2_N"),
             (39,"HDMI0_TX1P_PORT","TMDS_D1_P"),(41,"HDMI0_TX1N_PORT","TMDS_D1_N"),
             (45,"HDMI0_TX0P_PORT","TMDS_D0_P"),(47,"HDMI0_TX0N_PORT","TMDS_D0_N"),
             (51,"HDMI0_TX3P_PORT","TMDS_CLK_P"),(53,"HDMI0_TX3N_PORT","TMDS_CLK_N"),
             (63,"HDMITX0_SCL_M0","HDMI_SCL_3V3"),(65,"HDMITX0_SDA_M0","HDMI_SDA_3V3"),
             (69,"HDMI0_TX_ON_H","HDMI_MODE_H"),
             (31,"GND","GND"),(32,"GND","GND"),(37,"GND","GND"),(38,"GND","GND"),
             (43,"GND","GND"),(44,"GND","GND"),(49,"GND","GND"),(50,"GND","GND"),
             (55,"GND","GND"),(61,"GND","GND"),(62,"GND","GND"),(68,"GND","GND")],
    "USB": [(22,"USB20_HOST0_DP","USB_TOUCH_P"),(24,"USB20_HOST0_DM","USB_TOUCH_N"),
            (19,"GND","GND"),(20,"GND","GND"),(25,"GND","GND"),(26,"GND","GND")],
    "PANEL": [(79,"GPIO3_D0","TP_SDA"),(81,"GPIO3_C7","TP_SCL"),
              (84,"GPIO3_B1","LCD_BL_PWM"),(99,"GPIO3_A6","LCD_RST_N")],
  },
}

SHORT = {
  "VDD_DCIN":"VIN 5-20V","GND":"GND","PMIC_EXT_EN_OUT":"PMIC EN 4V","PWRON_L":"KEY_N",
  "RESET_L":"RESET_N","UART2_TX_M0_DEBUG":"UART2 TX 3V3","UART2_RX_M0_DEBUG":"UART2 RX 3V3",
  "GPIO1_A4":"HOST0 EN","GPIO3_C0":"TP INT_N","GPIO3_C1":"TP RESET_N","GPIO3_C2":"ACC_N",
  "GPIO0_D4":"CAN2 RX","GPIO0_D5":"CAN2 TX","GPIO3_B1":"PWM2 M1","GPIO3_A6":"LCD RESET_N",
  "GPIO3_D0":"I2C5 SDA","GPIO3_C7":"I2C5 SCL","HDMITX0_HPDIN_M0":"HDMI0 HPD",
  "HDMITX0_SCL_M0":"HDMI0 SCL","HDMITX0_SDA_M0":"HDMI0 SDA","HDMI0_TX_ON_H":"TMDS MODE",
  "USB20_HOST0_DP":"HOST0 D+","USB20_HOST0_DM":"HOST0 D-",
}

GROUPS = [
    ("input","01  台架输入及模组电源 / 12 V BENCH POWER",
     "12 V regulated bench supply only. F1, D1 and D2 are not vehicle load-dump qualification."),
    ("rails","02  外设电源 / SWITCHED 5 V & 3.3 V",
     "The CM3588 PMIC releases the carrier rails. First verify power-up, output ripple and thermal limits."),
    ("tmds","03  HDMI 输出及端接 / HDMI0 TMDS",
     "1080p60 bring-up target. AC coupling is on the module. HDMI_MODE_H enables the 499-ohm bias network."),
    ("ddc","04  HDMI 控制及供电 / DDC, HPD & 5 V",
     "Sideband interfaces use 3.3 V at CM3588. No CEC, eARC or HDMI input in this revision."),
    ("panel","05  四通道屏及触控 / DSI0 + I2C TOUCH",
     "Pinout follows CM3588 NAS SDK CON7. Fit only a confirmed panel/adapter and matching firmware."),
    ("usb","06  USB 触控 / USB2 HOST0",
     "Type-A host for a USB HID touch panel. Verify VBUS current limit and power sequencing."),
    ("debug","07  调试和按键 / UART2 & KEYS",
     "UART2 is 3.3 V, 1.5 Mbaud. Use preprogrammed CM3588 eMMC. VDC_MODE left open (auto start)."),
    ("car","08  台架车辆接口 / CAN2 & ACC",
     "Bench only. ACC is opto-isolated; CAN shares board GND. TERM jumper defaults open."),
    ("pins1","09  模组备用脚 / CON1 & CON2 AUDIT",
     "Open pins are deliberate at the carrier. Module-only analog return is unused; all documented digital grounds are connected."),
    ("pins2","10  模组备用脚 / CON3 & CON4 AUDIT",
     "Full physical contact inventory. Keep all digital grounds and preserve the four connector orientations in PCB review."),
]


def read_pin_table():
    with PIN_TABLE.open(encoding="utf-8",newline="") as f:
        rows = list(csv.DictReader(f,delimiter="\t"))
    t = {(int(r["connector"]),int(r["pin"])):r["name"] for r in rows}
    if len(rows)!=400 or set(t)!={(j,i) for j in range(1,5) for i in range(1,101)}:
        raise ValueError("CM3588 library table has incomplete or repeated physical pins")
    return t


def module_label(name):
    return SHORT.get(name,name.replace("MIPI_DPHY0_TX_","DSI0 ").replace("HDMI0_TX","TMDS ").replace("_PORT",""))


def spans(it,n):
    it=iter(it)
    while part:=list(islice(it,n)):
        yield part


def pin_list(rows):
    return [(str(pin),name,typ,side) for pin,name,typ,side in rows]


def basic_pins(assign):
    return [(str(i),label,"Passive","L" if i<=len(assign)//2 else "R")
            for i,label in enumerate(assign,1)]


class Draft:
    def __init__(self):
        self.docs={}
        self.parts=[]
        self.groups={key:{"id":key,"title":title,"note":note,"new_page":True,"anchors":[],"unit_members":[]}
                     for key,title,note in GROUPS}

    def use(self,ref,mpn,value,group,pins,nets,*,nc=(),kind=None,package=None):
        if ref in {p["ref"] for p in self.parts}:
            raise ValueError(f"duplicate designator {ref}")
        pads={p for p,_,_,_ in pins}
        net={str(k):v for k,v in nets.items()}
        nc={str(k) for k in nc}
        if pads!=set(net)|nc or set(net)&nc:
            raise ValueError(f"{ref}: terminals must be bound or explicit NC")
        units=add_device(self.docs,ref,mpn,{"1":pins},kind=kind,package=package)
        self.parts.append(dict(ref=ref,mpn=mpn,value=value,units=units,nets=net,nc=sorted(nc)))
        self.groups[group]["anchors"].append(ref)

    def two(self,ref,kind,value,group,left,right,*,mpn=None,package=None):
        anode=kind in {"diode","led","tvs"}
        pins = pin_list([(2 if anode else 1,"A" if anode else "1","Passive","L"),
                         (1 if anode else 2,"K" if anode else "2","Passive","R")])
        self.use(ref,mpn or value,value,group,pins,{2 if anode else 1:left,1 if anode else 2:right},
                 kind=kind,package=package)

    def R(self,i,value,group,a,b):
        self.two(f"R{i}","resistor",value,group,a,b,package="0603")
    def C(self,i,value,group,a,b="GND",package="0603"):
        self.two(f"C{i}","cap",value,group,a,b,package=package)

    def B(self,ref,mpn,group,pins,nets,*,nc=(),package=None,value=None):
        self.use(ref,mpn,value or mpn,group,pin_list(pins),nets,nc=nc,package=package)

    def J(self,ref,mpn,value,group,by_number,*,package=None,both=False):
        pins = pin_list([(i,desc,"Passive","R" if both and k%2 else "L")
                         for k,(i,desc,_) in enumerate(by_number)])
        self.use(ref,mpn,value,group,pins,{i:net for i,_,net in by_number if net is not None},
                 nc=[i for i,_,net in by_number if net is None],package=package)

    def Q(self,i,group,gate,drain,source):
        self.B(f"Q{i}","2SK3018W",group,[(1,"G","In","L"),(2,"S","Passive","R"),(3,"D","Passive","R")],
               {1:gate,2:source,3:drain},package="SOT-323")

    def switch(self,i,group,en,out,limit,rilim,val):
        self.B(f"U{i}","TPS2553DBVR",group,[(1,"IN","Power","L"),(2,"GND","Power","L"),(3,"EN","In","L"),
               (4,"FAULT_N","Out","R"),(5,"ILIM","Passive","R"),(6,"OUT","Out","R")],
               {1:"VCC_5V",2:"GND",3:en,5:limit,6:out},nc=[4],package="SOT-23-6")
        self.R(rilim,val,group,limit,"GND")

    def module(self):
        table=read_pin_table()
        route_units={
            (1,"PWR"):"input",(1,"DBG"):"debug",(2,"DSI"):"panel",
            (3,"HDMI"):"ddc",(3,"USB"):"usb",(3,"PANEL"):"panel",(3,"CAR"):"car",
            (4,"HDMI"):"tmds",(4,"USB"):"usb",(4,"PANEL"):"panel"}
        for k in range(1,5):
            ref=f"J10{k}"
            sub={}
            nets={}
            for subname, entries in ACTIVE[k].items():
                for no,label,n in entries:
                    if table[k,no]!=label or str(no) in nets:
                        raise ValueError(f"CON{k}.{no}: {label!r} does not match {table[k,no]!r}")
                    nets[str(no)]=n
                sub[subname]=[(str(no),module_label(label),"Passive","L" if i%2==0 else "R")
                              for i,(no,label,_) in enumerate(entries)]
                self.groups[route_units[k,subname]]["unit_members"].append(f"{ref}/{ref}.{subname}")
            # Don't collapse grounds into a fake shared physical pin.
            other=sorted(set(range(1,101))-{int(p) for p in nets})
            nc=[]
            for i,pins in enumerate(spans(other,32),1):
                section=list(pins)
                for no in section:
                    if table[k,no]=="GND":
                        nets[str(no)]="GND"
                    else:
                        nc.append(str(no))
                sub[f"AUX{i}"]=[(str(no),table[k,no],"Passive","L" if j<len(pins)//2 else "R")
                                for j,no in enumerate(section)]
            units=add_device(self.docs,ref,MPN,sub,package="DF40HC 0.4 mm, 100 contacts")
            self.parts.append(dict(ref=ref,mpn=MPN,value=f"CM3588 CON{k} / 100-pin",units=units,nets=nets,nc=nc))
            self.groups["pins1" if k<=2 else "pins2"]["anchors"].append(ref)

    def power(self):
        g="input"
        self.J("J1","B2P-VH(LF)(SN)","12 V bench input",g,[(1,"+12V","BENCH_12V"),(2,"RETURN","GND")])
        self.two("F1","fuse","3 A / 125 V",g,"BENCH_12V","BENCH_FUSED",mpn="0451003.MRL",package="2410")
        self.two("D1","diode","SS54 series",g,"BENCH_FUSED","VCC_12V_SOM",mpn="SS54",package="SMB")
        self.two("D2","tvs","SMBJ12A",g,"GND","VCC_12V_SOM",package="SMB")
        self.C(1,"47u / 25V",g,"VCC_12V_SOM",package="SMD electrolytic")
        self.C(2,"100n / 50V",g,"VCC_12V_SOM")
        self.R(1,"10k",g,"VCC_12V_SOM","PWR_LED")
        self.two("D3","led","AMBER",g,"PWR_LED","GND",package="0603")

        g="rails"
        self.B("U1","TPS54302DDCR",g,[(1,"GND","Power","L"),(2,"SW","Out","R"),(3,"VIN","Power","L"),
               (4,"FB","In","R"),(5,"EN","In","L"),(6,"BOOT","Passive","R")],
               {1:"GND",2:"BUCK_SW",3:"VCC_12V_SOM",4:"BUCK_FB",5:"BUCK_EN",6:"BUCK_BOOT"},package="SOT-23-6")
        self.R(2,"22k",g,"PMIC_EN_4V","BUCK_EN")
        self.R(3,"100k",g,"BUCK_EN","GND")
        self.C(3,"10u / 25V",g,"VCC_12V_SOM",package="1206")
        self.C(4,"100n / 25V",g,"VCC_12V_SOM")
        self.C(5,"100n / 16V",g,"BUCK_BOOT","BUCK_SW")
        self.two("L1","inductor","10uH >= 4A sat.",g,"BUCK_SW","VCC_5V",package="shielded power inductor")
        self.C(6,"22u / 10V",g,"VCC_5V",package="1206")
        self.C(7,"22u / 10V",g,"VCC_5V",package="1206")
        self.R(4,"49.9R",g,"VCC_5V","FB_SENSE")
        self.R(5,"100k 1%",g,"FB_SENSE","BUCK_FB")
        self.R(6,"13.3k 1%",g,"BUCK_FB","GND")
        self.C(8,"75p C0G",g,"FB_SENSE","BUCK_FB")
        self.B("U2","TLV75533PDBVR",g,[(1,"IN","Power","L"),(2,"GND","Power","L"),(3,"EN","In","L"),
               (4,"NC","Passive","R"),(5,"OUT","Out","R")],
               {1:"VCC_5V",2:"GND",3:"VCC_5V",5:"VCC_3V3"},nc=[4],package="SOT-23-5")
        self.C(9,"2.2u / 10V",g,"VCC_5V")
        self.C(10,"2.2u / 10V",g,"VCC_3V3")

    def hdmi(self):
        g="tmds"
        # Type A physical pin assignment, independently compared to carrier sheet 6.
        hdmi=[(1,"D2+","TMDS_D2_P"),(2,"D2 shield","GND"),(3,"D2-","TMDS_D2_N"),
              (4,"D1+","TMDS_D1_P"),(5,"D1 shield","GND"),(6,"D1-","TMDS_D1_N"),
              (7,"D0+","TMDS_D0_P"),(8,"D0 shield","GND"),(9,"D0-","TMDS_D0_N"),
              (10,"CLK+","TMDS_CLK_P"),(11,"CLK shield","GND"),(12,"CLK-","TMDS_CLK_N"),
              (13,"CEC",None),(14,"Utility",None),(15,"SCL","HDMI_SCL_5V"),(16,"SDA","HDMI_SDA_5V"),
              (17,"DDC ground","GND"),(18,"5V","HDMI_5V"),(19,"HPD","HDMI_HPD_PORT"),
              (20,"Shell","GND"),(21,"Shell","GND"),(22,"Shell","GND"),(23,"Shell","GND")]
        self.J("J201","HDMI Type-A 19P","HDMI OUT / 1080p60 target",g,hdmi)
        lanes=["TMDS_"+l+"_"+p for l in ("D2","D1","D0","CLK") for p in ("P","N")]
        self.R(7,"47k",g,"HDMI_MODE_H","GND")
        for i,n in enumerate(lanes,1):
            end=f"TMDS_BIAS_{i}"
            self.R(7+i,"499R 1%",g,n,end)
            self.Q(i,g,"HDMI_MODE_H",end,"GND")
        pads=[(1,"D1+","Passive","L"),(2,"D1-","Passive","L"),(3,"GND","Power","L"),
              (4,"D2+","Passive","L"),(5,"D2-","Passive","L"),(6,"NC","Passive","R"),
              (7,"NC","Passive","R"),(8,"GND","Power","R"),(9,"NC","Passive","R"),(10,"NC","Passive","R")]
        for i,chunk in enumerate(spans(lanes,4),4):
            self.B(f"D{i}","TPD4E05U06DQAR",g,pads,dict(zip((1,2,4,5),chunk))|{3:"GND",8:"GND"},
                   nc=[6,7,9,10],package="USON-10 DQA")

        g="ddc"
        self.switch(3,g,"VCC_5V","HDMI_5V","HDMI_ILIM",16,"210k 1%")
        self.C(11,"100n",g,"VCC_5V")
        self.C(12,"1u / 10V",g,"HDMI_5V")
        self.two("D6","diode","BAT54WS",g,"HDMI_5V","HDMI_DDC_PULLUP",package="SOD-323")
        for i,(sig,qn) in enumerate((("SCL",9),("SDA",10)),17):
            lo,hi=f"HDMI_{sig}_3V3",f"HDMI_{sig}_5V"
            self.R(i,"10k",g,"VCC_3V3",lo)
            self.R(i+2,"1.8k",g,"HDMI_DDC_PULLUP",hi)
            self.Q(qn,g,"VCC_3V3",hi,lo)
        self.R(21,"1.8k",g,"HDMI_HPD_PORT","HPD_QG")
        self.R(22,"47k",g,"HPD_QG","GND")
        self.R(23,"10k",g,"VCC_3V3","HPD_INV")
        self.R(24,"10k",g,"VCC_3V3","HDMI_HPD_3V3")
        self.Q(11,g,"HPD_QG","HPD_INV","GND")
        self.Q(12,g,"HPD_INV","HDMI_HPD_3V3","GND")
        for i,n in enumerate(("HDMI_SCL_5V","HDMI_SDA_5V","HDMI_HPD_PORT","HDMI_5V"),7):
            self.two(f"D{i}","tvs","PESD5V0S1UL",g,"GND",n,package="SOD-882")

    def panel(self):
        g="panel"
        fpc={1:"LCD_5V",2:"LCD_5V",3:"LCD_5V",4:"GND",5:"TP_SDA",6:"TP_SCL",7:"GND",8:"TP_INT_N",
             9:"GND",10:"LCD_BL_PWM",11:"GND",12:"LCD_RST_N",13:None,14:"TP_RST_N",15:"GND",
             16:"DSI_D3_N",17:"DSI_D3_P",18:"GND",19:"DSI_D2_N",20:"DSI_D2_P",21:"GND",
             22:"DSI_D1_N",23:"DSI_D1_P",24:"GND",25:"DSI_D0_N",26:"DSI_D0_P",27:"GND",
             28:"DSI_CLK_N",29:"DSI_CLK_P",30:"GND","A":"GND","B":"GND"}
        self.J("J202","FH12-30S-0.5SH(55)","DSI adapter / NAS CON7 pinout",g,
               [(p,n or "NC",n) for p,n in fpc.items()],both=True)
        self.switch(4,g,"VCC_5V","LCD_5V","LCD_ILIM",25,"20.0k 1%")
        self.C(13,"100n",g,"VCC_5V")
        self.C(14,"22u / 10V",g,"LCD_5V",package="1206")
        self.R(26,"2.2k",g,"VCC_3V3","TP_SDA")
        self.R(27,"2.2k",g,"VCC_3V3","TP_SCL")
        self.R(28,"100k",g,"LCD_BL_PWM","GND")

    def usb(self):
        g="usb"
        self.J("J203","USB Type-A 4P","Touch USB2 host",g,[(1,"VBUS","USB_TOUCH_5V"),(2,"D-","USB_TOUCH_N"),
                    (3,"D+","USB_TOUCH_P"),(4,"GND","GND"),("SH1","Shield","GND"),("SH2","Shield","GND")])
        self.switch(5,g,"USB2_PWR_EN","USB_TOUCH_5V","USB_ILIM",29,"43.2k 1%")
        self.R(30,"100k",g,"USB2_PWR_EN","GND")
        self.C(15,"100n",g,"VCC_5V")
        self.C(16,"150u / 10V",g,"USB_TOUCH_5V",package="SMD electrolytic")
        self.C(17,"100n",g,"USB_TOUCH_5V")
        self.B("D11","TPD2EUSB30DRTR",g,[(1,"D+","Passive","L"),(2,"D-","Passive","L"),(3,"GND","Power","R")],
               {1:"USB_TOUCH_P",2:"USB_TOUCH_N",3:"GND"},package="SOT DRT-3")
        self.two("D12","tvs","PESD5V0S1UL",g,"GND","USB_TOUCH_5V",package="SOD-882")

    def service(self):
        g="debug"
        self.J("J204","Header 1x3 / 2.54","UART2 3V3 / no power",g,
               [(1,"GND","GND"),(2,"TX from SOM","UART2_TX"),(3,"RX to SOM","UART2_RX")])
        self.two("SW1","key","RESET (NO)",g,"SOM_RESET_N","GND",package="normally-open SPST")
        self.two("SW2","key","POWER (NO)",g,"SOM_PWRKEY_N","GND",package="normally-open SPST")

        g="car"
        self.B("U6","SN65HVD230D",g,[(1,"TXD","In","L"),(2,"GND","Power","L"),(3,"VCC","Power","L"),
               (4,"RXD","Out","L"),(5,"VREF","Out","R"),(6,"CANL","Bi-Directional","R"),
               (7,"CANH","Bi-Directional","R"),(8,"RS","In","R")],
               {1:"CAN2_TX",2:"GND",3:"VCC_3V3",4:"CAN2_RX",6:"CAN_L",7:"CAN_H",8:"GND"},
               nc=[5],package="SOIC-8 D")
        self.C(18,"100n",g,"VCC_3V3")
        self.R(31,"10k",g,"VCC_3V3","CAN2_TX")
        self.B("D13","PESD2CAN",g,[(1,"CANH","Passive","L"),(2,"CANL","Passive","L"),(3,"GND","Passive","R")],
               {1:"CAN_H",2:"CAN_L",3:"GND"},package="SOT-23")
        self.J("J205","Header 1x3 / 2.54","Bench CAN",g,[(1,"CANH","CAN_H"),(2,"CANL","CAN_L"),(3,"GND","GND")])
        self.R(32,"120R 1%",g,"CAN_H","CAN_TERM")
        self.J("JP1","Header 1x2 / 2.54","TERM normally open",g,[(1,"TERM","CAN_TERM"),(2,"CANL","CAN_L")])

        self.J("J206","Header 1x2 / 2.54","ACC 12 V bench input",g,[(1,"ACC +","ACC_RAW"),(2,"ACC return","ACC_RET")])
        self.R(33,"1.8k / 0.25W",g,"ACC_RAW","ACC_LED")
        self.two("D14","diode","1N4148WS",g,"ACC_RET","ACC_LED",package="SOD-323")
        self.B("U7","LTV-817S",g,[(1,"LED A","Passive","L"),(2,"LED K","Passive","L"),
               (3,"EMITTER","Passive","R"),(4,"COLLECTOR","Out","R")],
               {1:"ACC_LED",2:"ACC_RET",3:"GND",4:"ACC_SENSE_N"},package="DIP4 SMD gull-wing")
        self.R(34,"10k",g,"VCC_3V3","ACC_SENSE_N")
        self.C(19,"100n",g,"ACC_SENSE_N")

    def output(self):
        self.module()
        self.power()
        self.hdmi()
        self.panel()
        self.usb()
        self.service()
        circuit={"schema":1,"project":PROJECT,"parts":self.parts}
        catalog={"schema":1,"documents":self.docs}
        rules={"paper":"A3","label_size":7,"groups":list(self.groups.values())}
        counts=Counter(n for part in self.parts for n in part["nets"].values())
        if any(n==1 for n in counts.values()):
            raise ValueError(f"single-end named nets {[k for k,v in counts.items() if v==1]}")
        return circuit,catalog,rules


def design():
    return Draft().output()

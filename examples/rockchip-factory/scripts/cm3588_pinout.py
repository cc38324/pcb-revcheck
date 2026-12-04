"""Extract the 400 numbered connector assignments from the locked CM3588 PDF."""
import argparse
from hashlib import sha256
from pathlib import Path
import re

PINOUT_SHA = "a7de8e3a5cdb048c0096a4ba7a428797b2af043c7b357666de26da323a3920bc"
PDF_URL = "https://wiki.friendlyelec.com/wiki/images/3/37/CM3588_Pinout_Interfaces.pdf"
# Coordinates for this exact PDF. Each tuple is connector, lower y, upper y, even pin column x.
BLOCKS = {2: [(1,0,1200,366.4)], 3: [(1,0,240,366.4),(2,300,1150,490.2)],
          4: [(2,0,700,490.2),(3,700,1150,503.7)], 5: [(3,0,1200,503.7)],
          6: [(3,0,320,503.7),(4,390,1150,460.1)], 7: [(4,0,1150,460.1)]}
HEADER = "connector\tpin\tname\tpdf_page"


def extract(path):
    import pymupdf
    if sha256(path.read_bytes()).hexdigest() != PINOUT_SHA:
        raise ValueError("CM3588 Pinout PDF differs from the version in the evidence lock")
    table = {}
    with pymupdf.open(path) as doc:
        for page,sections in BLOCKS.items():
            words = doc[page-1].get_text("words")
            by_row = {}
            for x,y,_,_,label,*_ in words:
                by_row.setdefault(round(y,1),[]).append((x,label))
            for section,lo,hi,even in sections:
                for x,y,_,_,label,*_ in words:
                    if not lo < y < hi or not re.fullmatch(r"[1-9]\d{0,2}",label):
                        continue
                    pin = int(label)
                    col = 108.3 if pin%2 else even
                    if pin>100 or abs(col-x)>.2:
                        continue
                    names = [t for sx,t in by_row[round(y,1)] if col+24 < sx < col+47]
                    key = (section,pin)
                    if len(names)!=1 or key in table:
                        raise ValueError(f"ambiguous pin name {key} p{page}: {names}")
                    table[key]=(names[0],page)
    if set(table) != {(i,n) for i in range(1,5) for n in range(1,101)}:
        raise ValueError("expected all 4 x 100 physical pins")
    return HEADER+"\n"+"\n".join(f"{i}\t{n}\t{name}\t{p}" for (i,n),(name,p) in sorted(table.items()))+"\n"


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf",type=Path)
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    result=extract(args.pdf)
    if args.out:
        with args.out.open("x",encoding="utf-8",newline="\n") as f:
            f.write(result)
    else:
        print(result,end="")

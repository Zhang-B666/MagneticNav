"""Build or check the offline Simplified Chinese UI face.

Build with Python 3.12+ and fonttools[woff] or fonttools plus brotlicffi.
The default build downloads a pinned revision of Google Fonts. --source-dir
accepts NotoSansSC[wght].ttf and OFL.txt from that revision for offline use.
--check reads the delivered WOFF2 and local interface files without downloading.
"""
import argparse
import hashlib
import io
from pathlib import Path
import re
from urllib.parse import quote
from urllib.request import urlopen

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT/'dist'
DEST = DIST/'vendor/fonts'
OUTPUT = DEST/'noto-sans-sc-ui.woff2'
LICENSE = DEST/'OFL-Noto-Sans-SC.txt'
REV = 'a85815a42757630ce188fdad368c2dfc444d4773'
URL = f'https://raw.githubusercontent.com/google/fonts/{REV}/ofl/notosanssc/'
TTF = 'NotoSansSC[wght].ttf'
SHA = {
    TTF: 'a3041811a78c361b1de50f953c805e0244951c21c5bd412f7232ef0d899af0da',
    'OFL.txt': '1c05c68c34f9708415aada51f17e1b0092d2cea709bf4a94cd38114f9e73d7d9',
}


def original(name, source_dir):
    if source_dir:
        data = (source_dir/name).read_bytes()
    else:
        with urlopen(URL+quote(name), timeout=60) as response:
            data = response.read(20_000_000)
    if hashlib.sha256(data).hexdigest() != SHA[name]:
        raise ValueError(f'Unexpected source checksum for {name}')
    return data


def ui_chars():
    files = [DIST/'index.html']
    files.extend(path for path in (DIST/'mission').rglob('*')
                 if path.suffix.lower() in ('.js', '.mjs', '.html', '.css', '.json'))
    chars = set()
    for path in files:
        text = path.read_text(encoding='utf-8-sig')
        chars.update(map(ord, text))
        chars.update(int(code,16) for code in re.findall(r'\\u([A-Fa-f0-9]{4})', text))
    return {c for c in chars if c>=0x2000 or c in (0xb7,0x394,0x3c3)}


def han(c):
    return 0x3400 <= c <= 0x9fff or 0xf900 <= c <= 0xfaff or 0x20000 <= c <= 0x323af


def common():
    # GB 2312 level one: 3,755 characters from rows 16 through 55.
    chars = {ord(s) for a in range(0xb0,0xd8) for b in range(0xa1,0xff)
             if (s:=bytes((a,b)).decode('gb2312',errors='ignore'))}
    assert len(chars)==3755
    return chars


def marks():
    extra=set(map(ord,'·‐‑–—‘’“”‥…‰※℃↗↘←↑→↓⇄−±≈≠≤≥○●◎★☆□■△▲▽▼◇◆㎡'))
    return extra | set(range(0x3000,0x3040)) | set(range(0xff01,0xff61)) | set(range(0xffe0,0xffe7))


def bake(raw):
    font = TTFont(io.BytesIO(raw), recalcTimestamp=False)
    chars = ui_chars() | common() | marks()
    required = {c for c in chars if han(c)}
    missing = required-set(font.getBestCmap())
    if missing:
        raise ValueError('Missing source ideographs: '+''.join(map(chr,sorted(missing))))
    opts = subset.Options()
    # Horizontal Simplified Chinese uses the default cmap. Exclude alternate
    # regional and vertical glyphs and leave ASCII to the Latin UI family.
    opts.layout_features=[]
    opts.drop_tables.extend(['BASE','vhea','vmtx','VORG'])
    opts.name_IDs=['*']
    opts.name_languages=['*']
    opts.hinting=True
    sub=subset.Subsetter(options=opts)
    sub.populate(unicodes=chars)
    sub.subset(font)
    instantiateVariableFont(font,{'wght':(400,400,700)},inplace=True)
    # Distinguish the subset from the installed desktop font and label
    # its new default instance correctly. Retain copyright and licensing.
    names=font['name']
    family='Noto Sans SC UI'
    replacement={1:family,2:'Regular',3:'NotoSansSCUI-Regular-2.004',
                 4:family+' Regular',6:'NotoSansSCUI-Regular',16:family,17:'Regular',25:'NotoSansSCUI'}
    for item in names.names:
        if item.nameID in replacement:
            item.string=replacement[item.nameID].encode(item.getEncoding())
    for key,value in replacement.items():
        names.setName(value,key,3,1,0x409)
    font.flavor='woff2'
    buf=io.BytesIO()
    font.save(buf)
    return buf.getvalue()


def check(raw,license_text):
    if hashlib.sha256(license_text).hexdigest()!=SHA['OFL.txt']:
        raise ValueError('Bundled license does not match upstream')
    font=TTFont(io.BytesIO(raw))
    axis=font['fvar'].axes[0]
    assert font.flavor=='woff2' and axis.axisTag=='wght'
    assert (axis.minValue,axis.defaultValue,axis.maxValue)==(400,400,700)
    assert font['OS/2'].usWeightClass==400
    chars=ui_chars()
    needed=(common()|{c for c in chars if han(c)}|set(range(0x3000,0x3040))
            |set(range(0xff01,0xff61))|set(map(ord,'，。！？《》“”‘’、：（）【】；—…　')))
    cmap=font.getBestCmap()
    if not needed.issubset(cmap):
        raise ValueError('Missing characters: '+''.join(map(chr,sorted(needed-set(cmap)))))
    assert not set(range(0x20,0x7f)).intersection(cmap)
    # Check outline variation rather than relying on metadata alone.
    from fontTools.pens.recordingPen import RecordingPen
    outlines=[]
    for weight in (400,500,600,700):
        glyphs=font.getGlyphSet(location={'wght':weight})
        pen=RecordingPen()
        for c in '航磁仿真':
            glyphs[cmap[ord(c)]].draw(pen)
        outlines.append(pen.value)
    assert all(a!=b for a,b in zip(outlines,outlines[1:]))
    print('WOFF2 bytes',len(raw),'characters',len(cmap),'Han',sum(map(han,cmap)))
    print('UI Han covered',sum(map(han,chars)),'GB2312 level 1 covered',len(common()))
    print('System symbol fallback',''.join(map(chr,sorted(chars-set(cmap)))) or 'none')
    print('SHA-256',hashlib.sha256(raw).hexdigest())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-dir',type=Path)
    parser.add_argument('--check',action='store_true')
    args=parser.parse_args()
    if args.check:
        return check(OUTPUT.read_bytes(), LICENSE.read_bytes())
    source=original(TTF,args.source_dir)
    license_text=original('OFL.txt',args.source_dir)
    raw=bake(source)
    check(raw,license_text)
    DEST.mkdir(exist_ok=True,parents=True)
    LICENSE.write_bytes(license_text)
    OUTPUT.write_bytes(raw)


if __name__=='__main__':
    main()

#!/usr/bin/env python3
"""Render a UET deck from a local JSON outline. No network or remote writes."""
import argparse
import base64
import hashlib
import io
import json
from pathlib import Path
from PIL import Image, ImageOps

ASSETS = Path(__file__).resolve().parent / 'uet_assets'
BLUE, INK, TEAL, WHITE = '114A9E', '152C44', '007D76', 'FFFFFF'
FONT = 'Inter'
IDENTITY = 'Vietnam National University, Hanoi\nVNU University of Engineering and Technology\nFaculty of Information Technology'


def stages(s):
    kind = s['kind']
    if not s.get('title'):
        raise ValueError('Cần title cho mỗi trang')
    if kind == 'modules':
        if not s.get('parts'):
            raise ValueError('modules cần có parts')
        return 1 + len(s['parts'])
    if s.get('steps'):
        return len(s['steps'])
    return 2 if kind in ('overview', 'quiz') else 1


def spec_path(base, spec):
    item = {'file': spec} if isinstance(spec, str) else spec
    return (base / item['file']).resolve(), item.get('crop')


def prepare(base, spec, assets, box):
    path, crop = spec_path(base, spec)
    with Image.open(path) as raw:
        image = ImageOps.exif_transpose(raw)
        if crop is not None:
            l, t, r, b = crop
            if not (0 <= l < r <= 1 and 0 <= t < b <= 1):
                raise ValueError(f'Vùng cắt không hợp lệ ở {path.name}')
            image = image.crop((round(l*image.width), round(t*image.height),
                                round(r*image.width), round(b*image.height)))
        out = io.BytesIO()
        image.save(out, format='PNG')
        data = out.getvalue()
        key = hashlib.sha256(data).hexdigest()[:20]
        assets[key] = data
        x, y, w, h = box
        scale = min(w/image.width, h/image.height)
        fw, fh = image.width*scale, image.height*scale
    return dict(type='image', key=key, alt=path.stem,
                box=[x+(w-fw)/2, y+(h-fh)/2, fw, fh])


def gallery_boxes(n, right):
    x, y, w, h = 60, 216, right-60, 424
    if n == 1:
        return [(x,y,w,h)]
    if n == 2:
        if w < 800:
            return [(x,y,w,202),(x,y+222,w,202)]
        return [(x,y,w*.49,h),(x+w*.51,y,w*.49,h)]
    if n == 3:
        return [(x,y,w*.51,204),(x,y+220,w*.51,204),(x+w*.53,y,w*.47,h)]
    if n == 4:
        return [(x+(j%2)*w*.51,y+(j//2)*220,w*.49,204) for j in range(4)]
    raise ValueError('Chọn 1 đến 4 hình cho mỗi lần trình chiếu')


def render(deck, base, expanded):
    images, output = {}, []
    slides = deck['slides']
    if not slides:
        raise ValueError('Thiếu slide')
    first = [1]
    for s in slides:
        first.append(first[-1]+(stages(s) if expanded else 1))
    chapters = [i for i, s in enumerate(slides) if s['kind']=='chapter']
    main_end = next((i for i, s in enumerate(slides) if s.get("appendix")), len(slides))
    chapter = 0
    for i, s in enumerate(slides):
        kind = s['kind']
        if kind == 'chapter':
            chapter += 1
        for step in range(stages(s)):
            parts = []
            title = s.get('title','')
            p = s['parts'][step-1] if step and kind=='modules' else {}
            src = s.get('source','')
            notes = '\n\n'.join(filter(None,[p.get('notes') or s.get('notes'),src,s.get('ref'),s.get('url')]))
            static = (step == len(s['steps'])-1) if s.get('steps') else (step == 0)
            page = dict(slide=i+1, step=step, kind=kind, title=title, notes=notes,
                        static=static, background=BLUE if kind=='cover' else WHITE, parts=parts)
            if s.get('supplement'):
                page['supplement'] = prepare(base, s['supplement'], images, [0,0,600,396])
            output.append(page)
            def text(label, value, box, size=25, color=INK, bold=False, align='left', **kw):
                if value:
                    parts.append(dict(type='text',role=label,value=value,box=box,
                                      size=size,color=color,bold=bold,align=align,**kw))
            def image(spec, box, **kw):
                parts.append({**prepare(base,spec,images,box),**kw})
            def bar(height, color):
                parts.append(dict(type='rect',box=[0,0,1280,height],color=color))
            def paragraphs(items,left=754):
                if not 1<=len(items)<=3:
                    raise ValueError('Dùng 1 đến 3 ý ở cột phải')
                row = 154 if len(items)==3 else 182
                y = 388-len(items)*row/2
                for k,(heading,body) in enumerate(items):
                    y0 = y+k*row
                    text('Label',heading,[left,y0,1218-left,36],22,TEAL,True)
                    text('Body',body,[left,y0+39,1218-left,row-45],23 if left>754 else 24)
            if kind == 'cover':
                bar(134,WHITE)
                image(deck.get('masthead',str(ASSETS/'vnu-uet-fit.png')),[60,9,335,116])
                text('Institution',deck.get('institution',IDENTITY),[467,19,748,99],18,BLUE,True,'right')
                text('Course',s.get('course'),[66,177,1148,42],21,'82E5D2',True)
                text('Title',title,[64,235,1152,167],60,WHITE,True)
                text('Subtitle',s.get('subtitle'),[66,425,1148,92],29,'82E5D2')
                text('Authors',s.get('authors'),[66,555,1148,111],21,WHITE)
                continue
            bar(106,BLUE)
            image(deck.get('logo',str(ASSETS/'uet.png')),[1132,8,108,89],logo=True)
            text('Source',src,[62,674,1075,32],14,'52677E',url=s.get('url',''))
            number = first[i]+(step if expanded else 0)
            text('Number',str(number).zfill(2),[1152,674,66,32],16,BLUE,True,'right')
            if kind == 'chapter':
                accent = TEAL if chapter%2 else 'CC592C'
                text('Section',f'PHẦN {chapter:02}',[64,156,1152,52],25,accent,True)
                text('Title',title,[62,222,1156,195],67,INK,True)
                text('Lead',s.get('lead'),[64,458,1090,160],30)
                continue
            text('Section',p.get('label',s.get('label')),[64,8,1040,28],18,'ADF0E4',True)
            text('Title',title,[62,36,1054,63],40 if len(title)<44 else 34,WHITE,True)
            if kind == 'agenda':
                if not 1<=len(chapters)<=7:
                    raise ValueError('agenda cần từ 1 đến 7 chapter')
                for j,index in enumerate(chapters):
                    y = 150 + (j+.5)*484/len(chapters) - 30
                    stop = chapters[j+1] if j+1<len(chapters) else main_end
                    end = first[stop]-1
                    span = str(first[index]) if first[index]==end else f'{first[index]}–{end}'
                    text('Order',f'{j+1:02}',[96,y,84,60],28,TEAL,True)
                    text('Chapter',slides[index]['title'].replace('\n',' '),[188,y,844,60],29,INK,True,go=index+1)
                    text('Range',span,[1032,y,138,60],22,BLUE,False,'right')
            elif kind == 'overview':
                text('Goal',s['goal'],[60,120,1160,86],26)
                for k,(spec,box) in enumerate(zip(s['images'],gallery_boxes(len(s['images']),708 if step else 1220))):
                    image(spec,box,move='figure'+str(k))
                if step:
                    for k, (name,key) in enumerate([('Đầu vào','input'),('Cách xử lý','method'),('Đầu ra','output')]):
                        text('Label',name,[746,212+146*k,474,32],21,TEAL,True)
                        text('Body',s[key],[746,248+146*k,474,104],23)
            elif kind == 'modules' and step:
                spec={'file':s['image'],'crop':p['crop']}
                if p.get('layout') == 'top':
                    # A 4.5:1 strip fits 265 px. Taller panels borrow space from the captions.
                    image(spec,[44,128,1192,408],back=True)
                    region = parts[-1]['box']
                    h = max(265, region[3])
                    region[1] = 128 + (h-region[3])/2
                    top = 128+h+22
                    roomy = h < 330
                    cols = p['points']
                    span = 1192/len(cols)
                    for k,(heading,body) in enumerate(cols):
                        left = 60+k*span
                        parts.append(dict(type='rect',box=[left,top,span-32,3],color='C2DFE0'))
                        text('Label',heading,[left,top+(19 if roomy else 9),span-32,34],24 if roomy else 22,TEAL,True)
                        text('Body',body,[left,top+(70 if roomy else 47),span-32,662-top-(70 if roomy else 47)],24 if roomy else 22,anchor='top')
                else:
                    image(spec,[38,126,682,525],back=True)
                    paragraphs(p['points'])
            elif kind == 'side':
                width=s.get('picture_width',692)
                image(s['image'],[36,126,width,523])
                paragraphs(s['points'],width+62)
            elif kind == 'wide' and not (s.get('lead') or s.get('detail')):
                # A standalone figure can use the space between the header and footer.
                image(s['image'], [44,114,1192,558])
            elif kind in ('wide','modules','quiz'):
                text('Lead',s['lead'],[60,116,1160,52],24)
                if s.get('steps'):
                    overview = s['steps'][step]
                else:
                    overview = {'file':s['image'],'crop':s['overview_crop']} if 'overview_crop' in s else s['image']
                image(overview,[44,174,1192,434])
                x,y,w,h = parts[-1]['box']
                if kind == 'modules':
                    # Targets use the visible overview as their coordinate system.
                    l,t,r,b=s.get('overview_crop',[0,0,1,1])
                    parts[-1]['targets']=[[(a-l)/(r-l),(c-t)/(b-t),(d-l)/(r-l),(e-t)/(b-t)]
                                           for a,c,d,e in (q['crop'] for q in s['parts'])]
                if kind == 'quiz' and not step:
                    l,t,r,b = s['mask']
                    if not (0<=l<r<=1 and 0<=t<b<=1):
                        raise ValueError('mask phải nằm trong hình')
                    text('Mask','?',[x+l*w,y+t*h,(r-l)*w,(b-t)*h],32,BLUE,True,'center',mask=True)
                detail_val = s['answer'] if (kind=='quiz' and step) else (s.get('detail') if (not s.get('steps') or step==len(s['steps'])-1) else '')
                text('Detail',detail_val,[60,614,1160,54],23,TEAL,True)
            elif kind == 'compare':
                items = s['items']
                if not 2<=len(items)<=4:
                    raise ValueError('compare dùng 2 đến 4 dòng')
                text('Lead',s['lead'],[60,122,1160,82],24)
                height=342/len(items)
                for row,entry in enumerate(items):
                    y=205+row*height
                    image(entry['image'],[60,y+5,142,height-10])
                    text('Label',entry['name'],[223,y,279,height],22,BLUE,True)
                    text('Body',entry['body'],[522,y,698,height],22)
                text('Finding',s['detail'],[60,555,1160,99],24,TEAL,True)
            elif kind == 'trace':
                text('Lead',s['lead'],[60,121,1160,89],23)
                for col,(name,hit,scope,micros) in enumerate(s['rows'][1:]):
                    left=60+col*590
                    text('Label',name,[left,227,570,52],28,BLUE,True)
                    text('Correct',hit,[left,287,570,99],70,TEAL if col else INK,True)
                    text('Unit','sự cố xác định đúng phiên bản nguồn',[left,392,575,47],23)
                    text('Scope',scope+' kết quả đúng mỗi quy mô, '+('không thừa' if col else 'thừa 13'),[left,447,570,43],22)
                    text('Latency','Chẩn đoán trung bình mất '+micros,[left,492,570,45],22)
                text('Finding',s['detail'],[60,556,1160,99],24,TEAL,True)
            elif kind == 'lines':
                text('Lead',s['lead'],[60,123,1160,72],24)
                step_h = 111 if len(s['items'])==4 else 121
                for idx,(num,head,desc) in enumerate(s['items']):
                    y=199+idx*step_h
                    text('Index',num,[61,y,92,step_h-4],25,TEAL,True)
                    text('Label',head,[165,y,233,step_h-4],24,BLUE,True)
                    text('Body',desc,[405,y,811,step_h-4],23)
                text('Finding',s['detail'],[60,574,1160,82],24,TEAL,True)
            elif kind == 'table': 
                rows = s['rows']
                if not 2<=len(rows)<=7 or not 2<=len(rows[0])<=6 or any(len(row)!=len(rows[0]) for row in rows):
                    raise ValueError('Kiểm tra bảng, gồm 2-7 hàng và 2-6 cột')
                widths = s.get('widths',[1]*len(rows[0]))
                if len(widths)!=len(rows[0]) or min(widths)<=0:
                    raise ValueError('Cần một chiều rộng dương cho mỗi cột')
                align = s.get('align', ['left'] + ['right'] * (len(rows[0])-1))
                if len(align)!=len(rows[0]) or any(a not in ('left','center','right') for a in align):
                    raise ValueError('Cần một giá trị left, center hoặc right cho mỗi cột')
                highlight = s.get('highlight')
                if highlight is not None and (type(highlight) is not int or not 1<=highlight<len(rows)):
                    raise ValueError('highlight phải là chỉ số hàng dữ liệu, tính từ hàng tiêu đề 0')
                text('Lead',s['lead'],[60,119,1160,80],23)
                height = min(325,len(rows)*77)
                parts.append(dict(type='table',box=[60,373-height/2,1160,height],rows=rows,
                                  widths=[a/sum(widths) for a in widths],align=align,highlight=highlight))
                text('Finding',s['detail'],[60,553,1160,100],24,TEAL,True)
            else:
                raise ValueError('Kiểu slide không có trong mẫu: '+kind)
    return output, images


def html(pages, images):
    template = (ASSETS/'player.html').read_text()
    encoded = {k:base64.b64encode(v).decode() for k,v in images.items()}
    content = json.dumps([pages,encoded],ensure_ascii=False).replace('<','\\u003c')
    return (template.replace('/*FONT*/',(ASSETS/'inter.css').read_text())
            .replace('<!--LICENSE-->', '<!--\n'+(ASSETS/'OFL.txt').read_text()+'\n-->')
            .replace('/*PAGES*/',content))


def export_pptx(outline, output, pages, images):
    """Keep the original UET slide masters. Zoom states belong to the HTML player."""
    import os, subprocess, tempfile, zipfile
    scripts=Path(__file__).resolve().parent
    runtime=Path(os.environ.get("CODEX_PRIMARY_RUNTIME",Path.home()/".cache/codex-runtimes/codex-primary-runtime/dependencies"))
    node=runtime/"node/bin/node"
    skill_root=Path.home()/".codex/plugins/cache/openai-primary-runtime/presentations"
    skills=sorted(skill_root.glob("*/skills/presentations"),key=lambda p:p.stat().st_mtime)
    env=os.environ.copy()
    if skills:
        env.setdefault("SK",str(skills[-1]))
    if "SK" not in env:
        raise RuntimeError("Set SK to the Presentations skill directory.")
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        (folder/"node_modules").symlink_to(runtime/"node/node_modules",target_is_directory=True)
        exporter=folder/"export.mjs"
        exporter.write_bytes((scripts/"export.mjs").read_bytes())
        with zipfile.ZipFile(scripts.parent/"archive/truoc-report-v2.zip") as archive:
            template=archive.extract("presentation.pptx",folder)
        parts=folder/"pages.json"
        parts.write_text(json.dumps([[p for p in pages if p.get("static", not p["step"])],{k:base64.b64encode(v).decode() for k,v in images.items()}],ensure_ascii=False))
        subprocess.run([node,"--check",exporter],check=True,env=env)
        subprocess.run([node,exporter,parts,outline.resolve(),template,folder/"result.pptx"],check=True,env=env,cwd=folder)
        output.write_bytes((folder/"result.pptx").read_bytes())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("outline",type=Path)
    parser.add_argument("--html",type=Path)
    parser.add_argument("--pptx",type=Path)
    parser.add_argument("--force",action="store_true")
    args=parser.parse_args()
    paths=[p.resolve() for p in (args.html,args.pptx) if p]
    if not paths or len(set(paths))!=len(paths) or args.outline.resolve() in paths:
        parser.error("Use --html or --pptx with distinct output paths.")
    for path in paths:
        if path.exists() and not args.force:
            parser.error(f"{path} already exists. Choose another path or use --force.")
        path.parent.mkdir(parents=True,exist_ok=True)
    deck=json.loads(args.outline.read_text(encoding="utf-8"))
    pages,images=render(deck,args.outline.resolve().parent,False)
    if args.html:
        args.html.write_text(html(pages,images),encoding="utf-8")
    if args.pptx:
        export_pptx(args.outline,args.pptx,pages,images)

if __name__=="__main__":
    main()

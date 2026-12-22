#!/usr/bin/env python3
"""Original MedHarmoniQ artwork. Requires Inter and librsvg (rsvg-convert)."""
from html import escape
from pathlib import Path
import subprocess

OUT = Path(__file__).resolve().parents[1] / 'assets'
OUT.mkdir(exist_ok=True)
B,N,T,A,P,M,W,L='#114A9E','#132F4B','#007972','#B44B16','#6444AC','#42627E','#FFFFFF','#CFDFEB'
SKY,MINT,PEACH,LILAC='#E8F2FF','#DEF5F0','#FFF0DD','#F0EAFF'
MID='middle'
COLS=[B,T,P,A]
LIGHT=[SKY,MINT,LILAC,PEACH]


class Art:
    def __init__(self,w=1600,h=1200):
        self.s=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" font-family="Inter, sans-serif">',
                '<defs><linearGradient id="ocean" x2="1" y2="0"><stop stop-color="#103D88"/><stop offset="1" stop-color="#007D82"/></linearGradient></defs>']
        self.rect(0,0,w,h,W)

    def rect(self,x,y,w,h,c,r=0,b='none',sw=3):
        self.s.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{c}" stroke="{b}" stroke-width="{sw}"/>')

    def dot(self,x,y,r,c,b='none',sw=4):
        self.s.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{c}" stroke="{b}" stroke-width="{sw}"/>')

    def path(self,d,c=T,w=6,f='none',dash=''):
        self.s.append(f'<path d="{d}" fill="{f}" stroke="{c}" stroke-width="{w}" stroke-linejoin="round" stroke-linecap="round" stroke-dasharray="{dash or "none"}"/>')

    def txt(self,x,y,v,z=46,c=N,b=False,a='start',gap=None):
        for i,t in enumerate(v.split('|')):
            self.s.append(f'<text x="{x}" y="{y+i*(gap or round(z*1.29))}" text-anchor="{a}" font-size="{z}" font-weight="{700 if b else 400}" fill="{c}">{escape(t)}</text>')

    def center(self,x,y,v,z=46,c=N,b=False,gap=None):
        self.txt(x,y,v,z,c,b,MID,gap)

    def arrow(self,x,y,end,c=T):
        self.path(f'M{x} {y}H{end}m-22 -18 22 18 -22 18',c,7)

    def tick(self,x,y,c=W,k=1):
        self.path(f'M{x-20*k} {y} l{14*k} {14*k} {28*k} {-32*k}',c,7*k)

    def number(self,x,y,n,c=B,r=48):
        self.dot(x,y,r,c)
        self.center(x,y+16,str(n),46,W,True)

    def save(self,name):
        f=OUT/(name+'.svg')
        f.write_text('\n'.join(self.s+['</svg>'])+'\n',encoding='utf-8')
        subprocess.run(['rsvg-convert','-o',str(f.with_suffix('.png')),str(f)],check=True)


def registry():
    g=Art()
    g.rect(115,15,1370,163,'url(#ocean)',38)
    g.center(800,88,'Chuyển đổi số: Hợp chuẩn Sổ bộ Quốc gia',60,W,True)
    g.center(800,145,'Gom dữ liệu nhiều bệnh viện về bảng dùng chung OMOP CDM',42,W)
    g.path('M800 178V345m-18 -23 18 23 18 -23 M800 841V987m-18 -23 18 23 18 -23',B,6)
    for y,dy in [(311,473),(593,593),(865,731)]:
        for s in [-1,1]:
            g.path(f'M{800+s*244} {y}L{800+s*166} {dy}',M,5,dash='12 14')
            g.dot(800+s*244,y,9,M)
    g.dot(800,593,222,SKY)
    g.dot(800,593,205,W,B,5)
    # Two reviewers at the shared chart.
    for x,c,f in [(738,B,SKY),(862,T,MINT)]:
        g.path(f'M{x-67} 625v-40q0 -63 67 -63t67 63v40Z',c,5,f)
        g.dot(x,488,43,PEACH,c,5)
        g.path(f'M{x-40} 481q7 -70 75 -34l8 32 -45 -11Z',c,4,c)
        g.path(f'M{x-20} 533l20 32 20 -32',c,5)
    g.rect(729,566,142,89,W,10,N,5)
    g.path('M744 611h24l13 -21 20 43 18 -31 12 9h22',A,6)
    g.center(800,697,'Cán bộ|chuyển đổi số',36,N,True,42)
    # Left: names and units. Right: raw values, missing records and local IDs.
    data=[
        ('Khác tên, cùng nghĩa','Huyết áp tâm thu:|ha_tt hay SBP?','M-28 -27h56v54h-56zM-28 -9h56M-6 -27v54'),
        ('Chữ lỗi lẫn vào số','Máy đo ghi "ERR"|ở cột kết quả','M0 -30l32 56h-64zM0 -9v14M0 16v.1'),
        ('Gần tên, ngược nghĩa','Tâm thu (ha_tt) vs|Tâm trương (ha_ttr)','M-29 -14h58l-14 -14M29 -14 15 0M29 14h-58l14 14M-29 14 -15 0'),
        ('Thiếu & trùng tại nguồn','Trống xét nghiệm,|trùng dòng bệnh nhân','M-15 16h-13v-47h39v12M-14 -17h41v48h-41zM-3 -3h19M-3 9h9'),
        ('Lệch đơn vị đo','Xét nghiệm thận:|mg/dL hay µmol/L','M-29 -29h29l33 33 -29 29 -33 -33zM-12 -16a4 4 0 1 0 .1 0'),
        ('Mã cục bộ từng viện','Cùng mã nhưng|khác người bệnh','M-33 -23h66v46h-66zM-21 -6a7 7 0 1 0 14 0a7 7 0 1 0 -14 0M-25 13q11 -16 22 0M7 -7h15M7 6h10')]
    for i,(name,ex,icon) in enumerate(data):
        x,c,light=(279,B,SKY) if i%2==0 else (1321,P,LILAC)
        y=246+i//2*268
        g.dot(x,y,48,light)
        g.s.append(f'<g transform="translate({x} {y})">')
        g.path(icon,c,6)
        g.s.append('</g>')
        g.center(x,y+101,name,44,c,True)
        g.center(x,y+150,ex,36,N,False,43)
    g.rect(85,1012,1430,165,MINT,32)
    g.center(800,1081,'Một cán bộ đối mặt hàng chục nguồn dữ liệu lệch chuẩn',46,T,True)
    g.center(800,1144,'Cần chuẩn hóa thành một sổ bộ thống nhất trước khi phân tích',41,N)
    g.save('04_so_bo')


def mini():
    for i in range(3):
        g=Art(480,310)
        c,f=COLS[i],LIGHT[i]
        if i==0:
            g.rect(12,13,456,284,f,40)
            g.center(240,100,'ha_tt = ?',76,B,True)
            g.center(240,181,'Tâm thu hay|tâm trương?',60,N,True,73)
        elif i==1:
            for x,label in [(82,'Nguồn'),(240,'Nạp'),(398,'Duyệt')]:
                g.rect(x-49,53,98,120,PEACH,25,A,8)
                g.path(f'M{x} 84v35',A,16)
                g.dot(x,143,9,A)
                g.center(x,243,label,44,N,True)
            for x in [148,306]:
                g.path(f'M{x} 113h26m-13 -15 13 15 -13 15',N,9)
        else:
            g.rect(8,25,464,119,f,30)
            g.center(240,111,'10M dòng',76,c,True)
            g.center(81,242,'Tệp v1',48,A,True)
            g.arrow(166,225,203,N)
            g.center(253,242,'v2',48,c,True)
            g.arrow(301,225,338,N)
            g.center(414,242,'Gold',48,T,True)
        g.save(['05a_cot','05b_ngoai_lai','05c_duyet'][i])


def related_work():
    headers=[(62,'VẤN ĐỀ CẦN GIẢI'),
             (808,'PHƯƠNG ÁN CÙNG HỌ & ĐIỂM YẾU'),
             (1588,'LỰA CHỌN CỦA MEDHARMONIQ')]
    rows=[
        (B,SKY,'01 · Chuẩn lược đồ đa viện',
         'Gom dữ liệu nhiều bệnh viện về một khung chung.',
         ('Bảng tự chế: khó mở rộng liên viện',
          'HL7 / FHIR: thiên về truyền từng hồ sơ lẻ'),
         'OMOP CDM 5.4',
         'Chuẩn sẵn 4 bảng phân tích đa trung tâm.|Lưu song song giá trị chuẩn & chuỗi gốc.'),
        (T,MINT,'02 · Kiểm soát lỗi đa bước',
         'Sửa lỗi nhiều chặng mà không mất bản gốc.',
         ('ETL 1 tầng: dễ ghi đè gốc, lọt lỗi sang báo cáo',
          'Data Lake thô: khó kiểm soát đầu ra sạch'),
         'Kiến trúc Medallion',
         'Tách rõ Bronze (giữ gốc) → Silver (kiểm định)|→ Gold (chỉ phát hành hồ sơ đạt chuẩn).'),
        (P,LILAC,'03 · Ghép cột & sửa an toàn',
         'Vừa xử lý lô lớn, vừa tránh sửa sai lâm sàng.',
         ('Chỉ khớp tên (COMA): bỏ sót khi cột viết tắt',
          'LLM cứng: yếu trên bảng, tốn kém, dễ sửa sai'),
         'System-1 leo thang + HITL',
         'Quy tắc xử lý nhanh ca rõ; đẩy ca mơ hồ|cho LLM tùy chọn và chuyên gia duyệt chốt.')]
    for stage,name in [(1,'06_related_work_s1'),(2,'06_related_work_s2'),(3,'06_related_work')]:
        g=Art(2400,870)
        for x,label in headers[:stage]:
            g.txt(x,54,label,30,M,True)
        for i,(c,f,problem,summary,options,choice,reason) in enumerate(rows):
            y=78+266*i
            g.rect(26,y,726,240,W,20,'#DCE6F0',3)
            g.rect(26,y+16,10,208,c,5)
            g.txt(62,y+101,problem,42,c,True)
            g.txt(62,y+162,summary,28,M)
            if stage>=2:
                g.rect(780,y,748,240,'#F5F7FA',20,'#D8E1EB',3)
                for j,option in enumerate(options):
                    baseline=y+100+60*j
                    g.dot(814,baseline-10,5,M)
                    g.txt(834,baseline,option,30,N)
            if stage>=3:
                g.rect(1556,y,818,240,f,20,c,4)
                g.dot(1612,y+57,24,c)
                g.tick(1612,y+57,W,0.6)
                g.txt(1654,y+73,choice,44,c,True)
                g.txt(1588,y+139,reason,34,N,gap=49)
        g.save(name)


def pillars():
    g=Art(2400,820)
    for j,(title,body,end) in enumerate([
        ('Tác tử hài hòa','Chuẩn hóa lược đồ (schema) đa nguồn.|Đẩy cột mơ hồ cho LLM & chuyên gia.','Chốt ngữ nghĩa · HITL 1'),
        ('Tác tử hiệu chỉnh','Chặn lỗi ở từng công đoạn.|Đề xuất sửa kèm bằng chứng.','Duyệt sửa an toàn · HITL 2'),
        ('Phát hành & Truy vết','Dữ liệu đổi, khóa cổng và kiểm định lại.|Lưu sổ cái và phiên bản để truy nguồn.','Kiểm định lại · Truy vết nguồn')]):
        x=400+800*j
        c,f=[B,P,T][j],[SKY,LILAC,MINT][j]
        g.dot(x,210,184,f)
        if j!=2:
            g.arrow(x+260,211,x+540,'#789DB9')
        if j==0:
            for k,name in enumerate(['ha_tt','ha_ttr']):
                y=114+110*k
                g.rect(x-247,y,198,85,W,16,c,5)
                g.center(x-148,y+56,name,44,c,True)
                g.path(f'M{x-49} {y+42}C{x+8} {y+42} {x-6} {y+42} {x+49} {y+42}',c,6)
                g.rect(x+49,y,198,85,c,16)
                g.center(x+148,y+56,['SBP','DBP'][k],44,W,True)
        if j==1:
            g.rect(x-190,67,380,274,W,22,P,6)
            g.center(x,122,'Cận đo bị đảo',42,P,True)
            g.center(x,204,'80     20',64,A,True)
            g.path(f'M{x-150} 236h300',L,4)
            g.center(x,311,'20     80',64,T,True)
            g.dot(x+178,324,55,P)
            g.tick(x+178,324,W,1.3)
        if j==2:
            g.rect(x-195,67,390,274,W,22,T,6)
            g.center(x,122,'Chạy lại DQ',42,T,True)
            g.center(x,180,'≥ 90% hồ sơ sạch',38,T,True)
            g.path(f'M{x-155} 204h310',L,4)
            g.center(x,249,'Truy vết phiên bản',34,M,True)
            g.rect(x-170,266,66,55,PEACH,14)
            g.center(x-137,306,'v1',36,A,True)
            g.center(x-35,306,'v2',36,T,True)
            g.center(x+73,306,'Gold',36,T,True)
            for dx in (-93,-3):
                g.path(f'M{x+dx+26} 293h-26m10 -10 -10 10 10 10',T,5)
            g.dot(x+183,324,55,T)
            g.tick(x+183,324,W,1.3)
        g.center(x,481,title,65,c,True)
        g.center(x,571,body,39,N,False,63)
        g.rect(x-365,703,730,89,f,44)
        g.center(x,760,end,36,c,True)
    g.save('06_giai_phap')


def quality():
    g=Art()
    g.path('M82 110V950',L,8)
    for i,(y,title,ex) in enumerate([(88,'33 luật SQL','Kiểm tra mã, ngày, giá trị thiếu và bản ghi trùng.'),
                                      (454,'Chuẩn hóa đơn vị','Đưa creatinine về cùng đơn vị trước khi so sánh.'),
                                      (738,'Thống kê và học máy','IQR và Isolation Forest tìm ngoại lệ. PSI đo độ lệch phân phối.')]):
        g.number(82,y-8,i+1,COLS[i],54)
        g.txt(179,y+10,title,65,COLS[i],True)
        if i!=2:g.txt(179,y+89,ex,49)
    x=178
    for n,lab,c,f in [(15,'ERROR',A,PEACH),(11,'WARNING',B,SKY),(6,'REVIEW',P,LILAC),(1,'INFO',T,MINT)]:
        w={'WARNING':395,'REVIEW':329,'ERROR':315,'INFO':245}[lab]
        g.rect(x,232,w,99,f,18)
        g.center(x+w/2,298,f'{n} {lab}',46,c,True)
        x+=w+24
    g.rect(177,587,1364,8,L,4)
    g.txt(177,835,'IQR và Isolation Forest tìm ngoại lệ.',49)
    g.txt(177,903,'PSI phát hiện thay đổi phân phối.',49)
    g.path('M82 936v64m-20 -20 20 20 20 -20',T,7)
    g.rect(20,1022,1550,151,'url(#ocean)',27)
    g.center(795,1116,'issue_group   ·   Nhóm phát hiện kèm bằng chứng',52,W,True)
    g.save('13_kiem_dinh')


def demo():
    g=Art(2400,820)
    g.path('M282 117H2118',L,11)
    data=[
        ('Nạp & Harmonize','/','BV Viết tắt lạ - Unseen|hybrid hoặc heuristic','Thử ≤ 200 dòng','Xác nhận nạp CDM &|tự động kiểm tra DQ'),
        ('Dashboard','/dashboard','Theo dõi tiến độ DQ|và nhật ký mỗi 3 giây.','Luật','Mở Luật kiểm tra.|Cấu hình áp dụng toàn DB.'),
        ('Duyệt & Gold','/duyet-va-gold','Đề xuất sửa lỗi (N)|Duyệt hoặc giữ nguyên.','Chạy lại DQ ngay','Khi đạt ngưỡng 90%|chọn Phát hành Gold.'),
        ('Benchmark','/benchmark','Chọn lần chạy|Harmonization','So sánh hai CSV','021823 · Hybrid d1.3-ultra|021622 · heuristic, llm_only')]
    for j,(title,slug,action,key,end) in enumerate(data):
        x=282+j*612
        c=COLS[j]
        g.dot(x,117,91,LIGHT[j])
        g.number(x,117,'0'+str(j+1),c,68)
        g.center(x,296,title,56,c,True)
        g.center(x,366,slug,42,M)
        g.center(x,469,action,43,N,False,61)
        g.center(x,634,key,46,c,True)
        g.center(x,711,end,40,N,False,55)
    g.save('16_demo')


def design():
    g=Art()
    g.txt(38,79,'01    Chất lượng ánh xạ',61,B,True)
    for i,(n,v) in enumerate([('3','lược đồ quen'),('3','lược đồ lạ'),('6','cấu hình')]):
        x=270+520*i
        g.dot(x,243,104,SKY if i<2 else MINT)
        g.center(x,285,n,118,B if i<2 else T,True)
        g.center(x,437,v,53,N,True)
    g.center(530,264,'+',75,M)
    g.path('M1050 131V453',L,4)
    g.path('M36 518H1564',L,4)
    g.txt(38,625,'02    Toàn tuyến Bronze → Gold',61,T,True)
    for i,(a,b) in enumerate([('100K','3 lượt'),('1M','3 lượt'),('10M','3 lượt'),('1M','3 lượt · lỗi ×10')]):
        x=200+395*i
        g.rect(x-180,707,360,212,PEACH if i==3 else MINT,22)
        g.center(x,805,a,76,A if i==3 else T,True)
        g.center(x,880,b,44,N)
    g.txt(40,1032,'100 dòng nguồn → 1 người bệnh → 23 bản ghi Silver',51,N,True)
    g.txt(40,1131,'12 lượt độc lập  ·  Báo cáo trung vị từng nhóm',49,M)
    g.save('18_thiet_ke')


def agents():
    g=Art()
    for j,(name,nums,cap,c) in enumerate([('Hài hòa offline',[1.18,1.20,1.23],1.5,B),
                                           ('Tạo đề xuất sửa',[21.05,33.82,199.76],225,T)]):
        x=800*j
        g.center(x+400,90,name,61,c,True)
        g.center(x+400,171,'Trung vị (ms)',46,M)
        for i in range(4):
            y=880-i*194
            g.path(f'M{x+116} {y}h645',L if i else M,3)
            g.txt(x+95,y+13,str(round(cap*i/3,1)).removesuffix('.0').replace('.',','),40,M,False,'end')
        for i,n in enumerate(nums):
            u=x+228+i*211
            y=880-582*n/cap
            g.rect(u-63,y,126,880-y,c if i==2 else ['#7EA9DC','#50BEB2'][j],5)
            g.center(u,y-26,f'{n:.2f}'.replace('.',','),51,c,True)
            g.center(u,955,['100K','1M','10M'][i],49,N,True)
        g.rect(x+34,1039,732,124,[SKY,MINT][j],24)
        g.center(x+400,1118,['Mẫu ≤ 1.000 dòng','147 → 1.381 → 14.229 lỗi'][j],48,c,True)
    g.path('M799 37V1165',L,3)
    g.save('20_hai_tac_tu')


def pipeline():
    g=Art()
    g.txt(28,71,'Thời gian theo công đoạn (giây)',60,N,True)
    # Stage medians are independent of the median elapsed time.
    colors=['#74A5D6',B,T,'#D7692D',P]
    data=[(.336,.910,.994+.916,.021+.079,.034),(3.098,9.378,4.885+4.470,.034+1.080,.278),
          (31.404,109.232,42.376+36.522,.2+48.391,4.707)]
    for x,c,s in zip([32,356,626,924,1335],colors,['Bronze','Silver','DQ 1+2','Đề xuất + sửa','Gold']):
        g.rect(x,143,43,43,c,8)
        g.txt(x+59,182,s,43,N)
    for i,(vals,total) in enumerate(zip(data,['3,332 s','23,579 s','268,437 s'])):
        y=255+143*i
        g.txt(29,y+66,['100K','1M','10M'][i],53,N,True)
        x=204
        for j,(v,c) in enumerate(zip(vals,colors)):
            w=v/sum(vals)*1014
            g.rect(x,y,w,96,c)
            if w>178:
                g.center(x+w/2,y+64,f'{v:.2f}'.replace('.',','),43,W,True)
            x+=w
        g.txt(1575,y+66,total,54,N,True,'end')
    g.txt(30,728,'Mỗi thanh biểu diễn tỷ trọng thời gian ở một quy mô.',45,M)
    g.path('M30 791H1570',L,4)
    g.txt(28,898,'Thông lượng (dòng nguồn/s)',56,N,True)
    for i,v in enumerate(['30.008','42.411','37.253']):
        x=268+i*532
        g.center(x,1013,['100K','1M','10M'][i],46,M)
        g.center(x,1130,v,89,T if i==2 else B,True)
    g.save('21_toan_tuyen')


def stress():
    g=Art()
    g.rect(220,45,46,46,B,6)
    g.txt(288,86,'500 phép đo',51,B,True)
    g.rect(874,45,46,46,A,6)
    g.txt(942,86,'5.000 phép đo',51,A,True)
    for i,(name,unit,a,b,ratio) in enumerate([('Tạo đề xuất','ms','33,82','139,84','4,13'),
                                              ('Kiểm định lại','s','4,470','4,522','1,01'),
                                              ('Áp dụng sửa','s','1,080','44,525','41,22')]):
        x=270+530*i
        if i:g.path(f'M{x-265} 183V1086',L,3)
        g.center(x,267,name,56,N,True)
        g.center(x,344,'Trung vị ('+unit+')',44,M)
        g.path(f'M{x-219} 913h438',M,4)
        for j,val in enumerate([a,b]):
            u=x+(-112 if not j else 112)
            h=461*float(val.replace(',','.'))/float(b.replace(',','.'))
            c=[B,A][j]
            g.rect(u-76,913-h,152,h,c)
            g.center(u,888-h,val,52,c,True)
        g.rect(x-180,991,360,153,PEACH if i==2 else SKY,44)
        g.center(x,1096,'×'+ratio,83,A if i==2 else B,True)
    g.save('22_tai_loi')


def limits():
    g=Art()
    g.txt(32,83,'Hạn chế',64,B,True)
    g.txt(898,83,'Hướng phát triển',64,T,True)
    rows=[
        ('Thiếu nhãn lâm sàng','Chưa đo Precision, Recall|và tỷ lệ sửa đúng.','Đối chiếu với bác sĩ','Gắn nhãn từng bản ghi|và đo thời gian duyệt.'),
        ('6 lược đồ, 4 bảng OMOP','Chưa nạp từ vựng OHDSI|hay che thông tin cá nhân.','Kiểm thử EHR ẩn danh','Tích hợp Athena và|triển khai LLM nội bộ.'),
        ('Chi phí xử lý','Ghi sửa tăng 41,22×.|RSS đạt 2,85 GB ở 10M.','Cập nhật theo lô','Giữ Guard và sổ cái.|Phân vùng dữ liệu.'),
        ('Vận hành đa viện','Chưa đo bao phủ Gold|theo từng bệnh viện.','Gắn mã bệnh viện','Đo tỷ lệ qua cổng, thêm|SSO/RBAC và job queue.')]
    for j,(a,b,c,d) in enumerate(rows):
        y=227+j*261
        g.path(f'M34 {y-91}H1566',L,3)
        g.txt(32,y,a,49,B,True)
        g.txt(32,y+72,b,47,N)
        g.arrow(735,y+41,832)
        g.txt(898,y,c,49,T,True)
        g.txt(898,y+72,d,47,N)
    g.save('24_han_che')


def conclusion():
    g=Art(2400,820)
    for j,(label,number,context,lines) in enumerate([
        ('Hài hòa OMOP 5.4','97,83%','Top-1 của Hybrid','Giảm 81,1% output token|so với LLM-only trên|6 lược đồ giả lập.'),
        ('Kiểm toán bản sửa','38/38','unit test offline đạt','19 bộ sửa tạo FixOp.|Mặc định, LLM chỉ giải thích.|Mỗi lần sửa đều có dấu vết.'),
        ('Từ Bronze đến Gold','4,47 phút','cho 10 triệu dòng','Đạt 37.253 dòng nguồn/s.|Khi lỗi tăng 10×, thời gian|ghi sửa tăng 41,22×.')]):
        x=400+j*800
        c=[B,P,T][j]
        g.center(x,101,label,60,N,True)
        g.center(x,337,number,133,c,True)
        g.center(x,440,context,53,c,True)
        g.rect(x-78,500,156,9,c,4)
        g.center(x,608,lines,48,N,False,68)
        if j:g.path(f'M{x-400} 48V768',L,4)
    g.save('25_ket_luan')


if __name__=='__main__':
    registry()
    mini()
    related_work()
    pillars()
    quality()
    demo()
    design()
    agents()
    pipeline()
    stress()
    limits()
    conclusion()

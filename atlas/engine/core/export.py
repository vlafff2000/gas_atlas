"""Local static exports; no Chrome/CDN required. Plotly traces → Matplotlib."""
import base64
import io
import json
import re
import zipfile
from ...rich_text import mpl_text
from ...category_labels import labels as category_labels
import threading
import textwrap
import datetime
import numpy as np
import pandas as pd
from .export_combo import Areas,Bars,ghost,is_back,is_combo,overlay,sync
from .export_style import group_default_ticks,group_digits_on,group_thousands,grouping,ru_tick
from .export_scene import Names,collect,mark,place,unplaced
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment

LOCK=threading.RLock()

def safe_name(name):
    return re.sub(r'[^\w .-]','_',str(name)).strip(' .')[:100] or 'chart'

def safe_table(df):
    d=df.copy()
    for col in d.select_dtypes(include=['object','string']):
        d[col]=d[col].map(lambda v:"'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v)
    return d

def csv_bytes(df):
    return safe_table(df).to_csv(index=False,sep=';',decimal=',').encode('utf-8-sig')

def xlsx_bytes(tables):
    wb=Workbook(write_only=True)
    from openpyxl.cell import WriteOnlyCell
    for i,(name,df) in enumerate(tables.items()):
        name=re.sub(r'[\[\]:*?/\\]','_',name)[:25]+'_'+str(i+1)
        ws=wb.create_sheet(name); ws.freeze_panes='A2'
        headers=[]
        for col in df:
            c=WriteOnlyCell(ws,str(col)); c.font=Font(color='FFFFFF',bold=True); c.fill=PatternFill('solid',fgColor='243247'); headers.append(c)
        ws.append(headers)
        for row in safe_table(df).itertuples(index=False,name=None):
            vals=[]
            for v in row:
                if pd.isna(v): v=None
                elif isinstance(v,pd.Timestamp): v=v.to_pydatetime()
                elif isinstance(v,np.generic): v=v.item()
                vals.append(v)
            ws.append(vals)
    if not tables: wb.create_sheet('Нет данных')
    buffer=io.BytesIO(); wb.save(buffer); return buffer.getvalue()

def decode_arrays(value):
    """Normalize Plotly typed arrays before JSON→Figure and static rendering."""
    if isinstance(value,dict):
        if 'bdata' in value and 'dtype' in value:
            dtype=np.dtype(value['dtype'])
            if dtype.kind not in 'fiu' or dtype.itemsize not in (1,2,4,8):raise ValueError('Неподдерживаемый тип массива графика')
            data=np.frombuffer(base64.b64decode(value['bdata'],validate=True),dtype=dtype)
            if value.get('shape'):
                shape=tuple(int(v.strip()) for v in str(value['shape']).split(','))
                data=data.reshape(shape)
            return data.tolist()
        return {k:decode_arrays(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [decode_arrays(v) for v in value]
    return value


XL_PALETTE=['#4472C4','#ED7D31','#A5A5A5','#FFC000','#5B9BD5','#70AD47','#264478','#9E480E','#636363','#997300','#255E91','#43682B']
XL_TEXT='#595959';XL_GRID='#D9D9D9'

def fit_title(f,title,size):
    """Длинное название переносится на вторую строку: иначе оно выходит за край рисунка и обрезается (в Word и PDF)."""
    import textwrap
    if not title or '\n' in title:return title
    chars=max(20,int(f.get_figwidth()*72*0.86/(size*0.56)))     # средняя ширина буквы ≈ 0,56 кегля
    return '\n'.join(textwrap.wrap(title,chars)) if len(title)>chars else title


def excel_finish(f,ax,secondary,title,k,date_axis,categorical):
    """Вид стандартной диаграммы Excel (Office 2013+): палитра по порядку рядов, линии 2,25 пт, серый текст,
    только горизонтальные линии сетки (у точечной — и вертикальные), без рамки осей, рамка диаграммы #D9D9D9."""
    from matplotlib.colors import to_hex
    axes=[a for a in (ax,secondary) if a is not None];mapping={}
    def paint(color):
        try:key=to_hex(color,keep_alpha=False).lower()
        except ValueError:return color
        if key in ('#ffffff','#000000'):return color
        return mapping.setdefault(key,XL_PALETTE[len(mapping)%len(XL_PALETTE)])
    for a in axes:
        for line in a.get_lines():
            if len(line.get_xdata())<2 and line.get_marker() in (None,'None',''):continue
            if to_hex(line.get_color()).lower() in ('#000000','#ffffff'):continue
            own=getattr(line,'_own',())       # то, что задано в «Оформлении графиков», вид Excel не меняет
            if 'color' not in own:
                color=paint(line.get_color());hollow=line.get_markerfacecolor()=='white'
                line.set_color(color);line.set_markeredgecolor(color);line.set_markerfacecolor('white' if hollow else color)
            if line.get_linestyle() not in ('None','',' '):
                if 'width' not in own:line.set_linewidth(2.25)
                line.set_solid_capstyle('round');line.set_solid_joinstyle('round')
            if line.get_marker() not in (None,'None',''):
                if 'size' not in own:line.set_markersize(5.5)
                line.set_markeredgewidth(.75)
        for patch in a.patches:
            if 'color' not in getattr(patch,'_own',()):patch.set_facecolor(paint(patch.get_facecolor()))
            patch.set_edgecolor('none')
    for a in axes:
        a.tick_params(axis='both',length=0,labelsize=9*k,labelcolor=XL_TEXT,pad=5);a.xaxis.label.set_size(10*k);a.yaxis.label.set_size(10*k)
        a.xaxis.label.set_color(XL_TEXT);a.yaxis.label.set_color(XL_TEXT)
        for side in ('top','right','left'):a.spines[side].set_visible(False)
        a.spines['bottom'].set_visible(a is ax);a.spines['bottom'].set_color(XL_GRID);a.spines['bottom'].set_linewidth(.75)
    ax.grid(False);ax.grid(True,axis='y',color=XL_GRID,linewidth=.75,linestyle='-')
    if not date_axis and not categorical:ax.grid(True,axis='x',color=XL_GRID,linewidth=.75,linestyle='-')
    if secondary is not None:secondary.grid(False)
    ax.set_title('',loc='left');ax.set_title('',loc='right')
    ax.set_title(fit_title(f,title,14*k),loc='center',fontsize=14*k,fontweight='normal',color=XL_TEXT,pad=10)
    f.patch.set_facecolor('white');f.patch.set_edgecolor(XL_GRID);f.patch.set_linewidth(1.0)

def x_labels(ax,angle,width_mm,font_pt,date_axis,auto,categorical):
    """Наклон подписей оси X; число подписей подбирается по тому, сколько их помещается в ширину графика при этом наклоне:
    горизонтальная подпись занимает свою ширину, наклонная — проекцию на ось (ширина·cos + высота·sin), вертикальная — только высоту строки.
    Зазор между подписями — полтора размера шрифта. Заданные вручную деления оси X (``auto=False``) не трогаются."""
    import math
    from matplotlib.ticker import MaxNLocator,StrMethodFormatter
    from matplotlib.dates import DateFormatter
    if auto and not categorical:
        theta=math.radians(abs(angle))
        room=width_mm*.8*72/25.4                                  # ширина поля графика без полей осей, пт
        def fits(chars,ticks):                                    # помещаются ли ticks подписей из chars знаков при этом наклоне
            footprint=font_pt*.6*chars*abs(math.cos(theta))+font_pt*1.25*abs(math.sin(theta))+font_pt*1.5
            return ticks*footprint<=room
        if date_axis:
            from matplotlib import dates as md
            lo,hi=ax.get_xlim();days=abs(hi-lo)
            options=[('day',n,n) for n in (1,2,5,10,15)]+[('month',n,30.44*n) for n in (1,2,3,6)]+[('year',n,365.25*n) for n in (1,2,4,5,10,20,50,100)]
            chars={'day':10,'month':7,'year':4}
            unit,n,_=next((o for o in options if fits(chars[o[0]],int(days/o[2])+1)),options[-1])      # самый частый круглый шаг, при котором подписи помещаются
            ax.xaxis.set_major_locator({'day':lambda:md.DayLocator(interval=n),'month':lambda:md.MonthLocator(interval=n),'year':lambda:md.YearLocator(base=n)}[unit]())
            ax.xaxis.set_major_formatter(DateFormatter({'day':'%d.%m.%Y','month':'%m.%Y','year':'%Y'}[unit]))
        else:
            count=next((c for c in range(60,2,-1) if fits(6,c)),3)
            ax.xaxis.set_major_locator(MaxNLocator(nbins=count,steps=[1,2,2.5,5,10]));ax.xaxis.set_major_formatter(ru_tick('.10g'))
    ax.tick_params(axis='x',labelrotation=angle)
    for lab in ax.get_xticklabels():lab.set_ha('right' if 0<angle<90 else 'center')
    if angle==90:ax.tick_params(axis='x',labelrotation=90)


def manual_axes(ax,secondary,axes,date_axis,categorical):
    """Ручные границы и деления осей из «Оформления графиков» (``atlas/chart_format.parse_axes``). Сетка основных и дополнительных
    делений начинается с нижней границы оси; не заданное остаётся автоматическим."""
    from matplotlib.ticker import AutoLocator,FixedLocator
    from matplotlib import dates as md
    def ticks(lo,hi,step):
        count=int((hi-lo)/step+1e-9)
        return [lo+i*step for i in range(min(count,600)+1)] if step>0 and count>=0 else []
    def locator(unit,n):
        return {'year':md.YearLocator,'month':md.MonthLocator,'day':md.DayLocator}[unit](**({'base':n} if unit=='year' else {'interval':n}))
    def numeric(spec,get,put,axis):
        lo,hi=get();flip=lo>hi;a,b=sorted((lo,hi))
        a,b=spec.get('min',a),spec.get('max',b)
        if not a<b:return
        put((b,a) if flip else (a,b))
        if 'major' in spec:axis.set_major_locator(FixedLocator(ticks(a,b,spec['major'])))
        elif 'min' in spec or 'max' in spec:axis.set_major_locator(AutoLocator())
        if 'minor' in spec:axis.set_minor_locator(FixedLocator(ticks(a,b,spec['minor'])))
    for name,target in (('y',ax),('y2',secondary)):
        spec=axes.get(name)
        if spec and target is not None:numeric(spec,target.get_ylim,target.set_ylim,target.yaxis)
    spec=axes.get('x')
    if spec and not categorical:
        if date_axis and spec.get('dates'):
            lo,hi=ax.get_xlim()
            a=md.date2num(pd.Timestamp(spec['min']).to_pydatetime()) if 'min' in spec else lo
            b=md.date2num(pd.Timestamp(spec['max']).to_pydatetime()) if 'max' in spec else hi
            if a<b:ax.set_xlim(a,b)
            if 'major' in spec:
                ax.xaxis.set_major_locator(locator(spec['major']['unit'],spec['major']['n']))
                ax.xaxis.set_major_formatter(md.DateFormatter({'year':'%Y','month':'%m.%Y','day':'%d.%m.%Y'}[spec['major']['unit']]))
            if 'minor' in spec:ax.xaxis.set_minor_locator(locator(spec['minor']['unit'],spec['minor']['n']))
        elif not date_axis and not spec.get('dates'):numeric(spec,ax.get_xlim,ax.set_xlim,ax.xaxis)
    if any('minor' in axes.get(k,{}) for k in ('x','y')):
        ax.grid(True,which='minor',color='#f0f2f5',linewidth=.5);ax.tick_params(which='minor',length=2)
    if secondary is not None and 'minor' in axes.get('y2',{}):secondary.tick_params(which='minor',length=2)


def pick_key(v):
    """Ключ точки для ручного выбора подписей (Look.label_pick): число без «.0», дата — как пришла из программы (ГГГГ-ММ-ДД)."""
    if isinstance(v,(float,np.floating)) and float(v).is_integer():return str(int(v))
    if isinstance(v,(pd.Timestamp,np.datetime64,datetime.datetime,datetime.date)):
        t=pd.Timestamp(v);return t.strftime('%Y-%m-%d') if t==t.normalize() else t.isoformat()
    return str(v)


def point_labels(ax,x,y,family,size,opts,series=''):
    """Подписи значений у точек линии и облака (оформление ряда: положение, знаки, размер)."""
    place=opts.get('label_position','top');size=opts.get('label_size',size);decimals=opts.get('label_decimals')
    offset={'top':(0,4),'bottom':(0,-4),'left':(-4,0),'right':(4,0),'inside':(0,0),'center':(0,0)}.get(place,(0,4))
    ha={'left':'right','right':'left'}.get(place,'center');va={'top':'bottom','bottom':'top'}.get(place,'center')
    pick=opts.get('label_pick');pick=None if pick is None else set(pick)
    for xi,v in zip(x,y):
        if v is None or not np.isfinite(v):continue
        if pick is not None and pick_key(xi) not in pick:continue
        text=group_thousands(f'{v:.{decimals if decimals is not None else 1}f}' if decimals is not None else f'{v:g}').replace('.',',')
        angle=opts.get('label_angle')
        rot={'rotation':float(angle),'rotation_mode':'anchor'} if angle else {}
        if angle and place in('top','bottom'):ha='left' if (angle>0)==(place=='top') else 'right'
        mark(ax.annotate(text,(xi,v),xytext=offset,textcoords='offset points',ha=ha,va=va,fontsize=size,family=family,**rot),f'label:{series}:{pick_key(xi)}',series=series,point=pick_key(xi))


def value_labels(ax,bars,values,family,size,opts=None,keys=None,series=''):
    """Подписи значений над столбцами: целые числа, строго над столбиком. Если текст шире столбца, он ставится вертикально, чтобы соседние подписи не налезали."""
    opts=opts or {};size=opts.get('label_size',size);decimals=opts.get('label_decimals',0)
    pts=ax.get_position().width*ax.figure.get_figwidth()*72/(abs(np.diff(ax.get_xlim())[0]) or 1)
    pick=opts.get('label_pick');pick=None if pick is None else set(pick)
    for i,(rect,v) in enumerate(zip(bars,values)):
        if v is None or not np.isfinite(v):continue
        if pick is not None and keys is not None and pick_key(keys[i]) not in pick:continue
        own=opts.get('captions');text=str(own[i]) if own is not None and i<len(own) else group_thousands(f'{v:.{decimals}f}' if decimals else f'{v:.0f}').replace('.',',')
        if own is not None and not text:continue      # свой текст: пустой — подписи нет
        wide=max((len(line) for line in text.split('\n')),default=0)*size*.5>rect.get_width()*pts
        angle=opts.get('label_angle');turn=float(angle) if angle is not None else (90 if wide else 0)
        up=v>=0;edge=rect.get_y()+rect.get_height() if up else rect.get_y()
        point=pick_key(keys[i]) if keys is not None and i<len(keys) else str(i)
        mark(ax.annotate(text,(rect.get_x()+rect.get_width()/2,edge),xytext=(0,2 if up else -2),textcoords='offset points',
                    ha='center',va='bottom' if up else 'top',fontsize=size,family=family,rotation=turn,rotation_mode='anchor' if turn else 'default'),f'label:{series}:{point}',series=series,point=point)

def _legend_key(label):
    # подпись «дд.мм.гггг…» (даты исследований ГДИ) сортируется по году, месяцу, дню
    m=re.match(r'(\d{2})\.(\d{2})\.(\d{4})',str(label))
    if m:return [int(m[3]),int(m[2]),int(m[1])]
    return [int(t) for t in re.findall(r'\d+',str(label))]

def _legend_skeleton(label):
    # «№ 5 · 2023-2024», «2023/24», «2023-2024 (прогноз)» — один вид: числа и разделители между ними схлопываются, скобки отбрасываются
    text=re.sub(r'\([^)]*\)','',str(label))
    return re.sub(r'#(?:\s*[-–/.]\s*#)*','#',re.sub(r'\d+','#',text)).strip()

def sort_legend(handles,labels):
    # годы, сезоны («2023/24», «2023-2024»), даты и номера групп — по возрастанию, как на экране (atlas.legend_order); остальные подписи не трогаем
    skeleton={_legend_skeleton(l) for l in labels}
    if len(labels)<2 or len(skeleton)!=1 or '#' not in skeleton.copy().pop():return handles,labels
    order=sorted(range(len(labels)),key=lambda i:_legend_key(labels[i]))
    return [handles[i] for i in order],[labels[i] for i in order]

def bar_look(t):
    """Ширина (доля), граница и непрозрачность столбцов из общего стиля графиков (atlas/chart_format.py); без него — как раньше."""
    meta=t.meta if isinstance(t.meta,dict) else {};own=set(meta.get('own',()));kw={}
    scale=meta.get('bar_width') if isinstance(meta.get('bar_width'),(int,float)) else 1.0
    if 'border' in own:kw.update(edgecolor=t.marker.line.color or '#333333',linewidth=(t.marker.line.width or 0)*.75)
    if 'alpha' in own and isinstance(t.opacity,(int,float)):kw['alpha']=t.opacity
    return scale,kw


def figure_bytes(fig,fmt='png',*args,**kwargs):
    """Файл графика (описание ниже у ``_figure_bytes``); числа делятся по разрядам, пока в оформлении не выключено ``group_digits``."""
    meta=fig.layout.meta if isinstance(fig.layout.meta,dict) else {}
    with grouping(group_digits_on((meta.get('style') or {}).get('chart'))):
        return _figure_bytes(fig,fmt,*args,**kwargs)


def _surface_axis(ax, name, spec, fontsize, traces=()):
    """Разные единицы и подписи выше и ниже нуля для оси уровня и давления."""
    from matplotlib.ticker import FuncFormatter
    from matplotlib.transforms import offset_copy
    right = name != 'y'
    pressure, level = '#1684c2', '#07977d'
    # Цвет берём из уже отформатированного ряда. При нескольких рядах одной
    # величины используется первый; переходные сегменты не являются измерениями.
    def series_color(positive):
        wanted = ('p_excess', 'p_wellhead') if positive else ('level',)
        candidates = [t for t in traces if (getattr(t, 'yaxis', None) or 'y') == name
                      and isinstance(t.meta, dict) and t.meta.get('metric') in wanted
                      and not t.meta.get('response_transition')]
        if positive:
            candidates.sort(key=lambda t: wanted.index(t.meta['metric']))
        for trace in candidates:
            color = getattr(getattr(trace, 'line', None), 'color', None) or getattr(getattr(trace, 'marker', None), 'color', None)
            if isinstance(color, str) and color:
                return color
        return pressure if positive else level
    def segment_color(part):
        return spec.get('surface_' + part + '_line_color') or spec.get('line_color') or series_color(part == 'pressure')
    old = ax.yaxis.get_major_formatter()
    def label(value, pos):
        if abs(value) < 1e-10:
            return '0'
        number = old(value, pos).replace('−', '-').lstrip('+')
        return ('+' if value > 0 else '') + number
    ax.yaxis.set_major_formatter(FuncFormatter(label))
    lo, hi = sorted(ax.get_ylim())
    if lo <= 0 <= hi:
        ax.axhline(0, color='#7c8790', linewidth=.8, linestyle='--', zorder=1)
    from ..modules.response import EXCESS_AXIS_LABEL
    title = ax.yaxis.label.get_text()
    shared = [part.strip() for part in title.split('\n') if part.strip()] if title != EXCESS_AXIS_LABEL else []
    ax.set_ylabel('')
    for tick, value in zip(ax.yaxis.get_major_ticks(), ax.get_yticks()):
        part = 'pressure' if value > 0 else 'level' if value < 0 else None
        color = (spec.get('surface_' + part + '_tick_color') or spec.get('color') or segment_color(part)) if part else (spec.get('color') or '#555555')
        tick.label1.set_color(color); tick.label2.set_color(color)
    # Штатная ось одноцветна, поэтому заменяем её двумя отрезками в координатах данных.
    spine = ax.spines['right' if right else 'left']
    spine.set_visible(False)
    if spec.get('line') is not False:
        for part, start, end in (('pressure', max(lo, 0), hi), ('level', lo, min(hi, 0))):
            if end > start:
                ax.plot([1 if right else 0] * 2, [start, end], transform=ax.get_yaxis_transform(),
                        color=segment_color(part), linewidth=spec.get('line_width', 1), clip_on=False, zorder=4)
    if spec.get('title_visible') is False:
        return
    side = 1 if right else -1
    ax.figure.canvas.draw()
    renderer = ax.figure.canvas.get_renderer()
    labels = ax.get_yticklabels()
    width = max((label.get_window_extent(renderer).width for label in labels if label.get_visible()), default=0)
    gap = width * 72 / ax.figure.dpi + 12
    transform = offset_copy(ax.get_yaxis_transform(), fig=ax.figure, x=side * gap, units='points')
    for part, start, end, default_color, default_text in (('pressure', max(lo, 0), hi, pressure, 'Давление Ризб / Руст, кгс/см²'),
                                                          ('level', lo, min(hi, 0), level, 'Уровень жидкости, м')):
        if end <= start:
            continue
        prefix = 'surface_' + part + '_'
        if spec.get(prefix + 'visible') is False:
            continue
        color = spec.get(prefix + 'color') or spec.get('color') or segment_color(part)
        shared_part = shared[-1] if part == 'pressure' and shared else shared[0] if part == 'level' and len(shared) > 1 else None
        text = mpl_text(spec.get(prefix + 'title') or shared_part or default_text)
        ax.plot([1 if right else 0] * 2, [start, end], transform=transform, color=segment_color(part), linewidth=.7, clip_on=False)
        for value in (start, end):
            ax.annotate('', xy=(1 if right else 0, value), xycoords=transform, xytext=(-side * 5, 0),
                        textcoords='offset points', arrowprops={'arrowstyle': '-', 'color': segment_color(part), 'lw': .7}, annotation_clip=False)
        text_transform = offset_copy(transform, fig=ax.figure, x=side * 10, units='points')
        height_pt = abs(end - start) / max(hi - lo, 1e-12) * ax.bbox.height * 72 / ax.figure.dpi
        size = spec.get(prefix + 'size', spec.get('title_size'))
        if size is None:
            size = min(fontsize, max(6, (height_pt - 6) / (max(1, len(text)) * .55)))
        if height_pt > 0:
            from .fonts import family_for
            font = spec.get(prefix + 'font') or spec.get('font')
            artist = ax.text(1 if right else 0, (start + end) / 2, text, transform=text_transform,
                             rotation=spec.get(prefix + 'rotation', 90), ha='center', va='center', color=color,
                             fontsize=size, clip_on=False, fontfamily=family_for(font) if font else None,
                             fontweight='bold' if spec.get(prefix + 'bold', spec.get('title_bold')) else 'normal',
                             fontstyle='italic' if spec.get(prefix + 'italic', spec.get('title_italic')) else 'normal')
            mark(artist, f'axis-title:{name}:{part}', axis=name)


def _figure_bytes(fig,fmt='png',dpi=300,width_mm=220,height_mm=None,compact=False,font='times',font_size=None,look='default',scene=None):
    """``font`` / ``font_size`` — шрифт (``atlas.engine.core.fonts.FONTS``) и основной размер в пт; заголовок и легенда масштабируются вместе с ним.
    ``look='excel'`` — вид диаграммы Excel (Office: Calibri, палитра, тонкие серые горизонтальные линии сетки, легенда внизу); шрифт — как выбран (по умолчанию Times New Roman).
    ``compact`` (листы приложений, ``height_mm`` задаёт высоту): график заполняет рисунок, легенда в одну-две строки под осями,
    не больше 6 делений на оси — числа не налезают друг на друга.
    ``scene`` — список, в который складывается сцена рисунка (``export_scene.collect``): элементы с именами и рамками в долях рисунка."""
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib import pyplot as plt
    from matplotlib.ticker import MultipleLocator, StrMethodFormatter
    from matplotlib.dates import AutoDateLocator, DateFormatter
    if fmt in ('xlsx','csv'):
        from .figure_data import figure_data_bytes
        return figure_data_bytes(fig,fmt)
    if fmt not in ('png','svg','pdf'):raise ValueError('Неподдерживаемый формат')
    if dpi not in (150,200,250,300,600,1200):raise ValueError('DPI должен быть 150, 200, 250, 300, 600 или 1200')
    if not 80<=width_mm<=300:raise ValueError('Ширина должна быть от 80 до 300 мм')
    from .fonts import family_for,check
    if look not in ('default','excel'):raise ValueError('Вид графика: default или excel')
    excel=look=='excel'
    font,font_size=check(font,font_size)
    base=font_size or (9.5 if compact else 12);k=base/(7 if compact else 9)
    traces=[t for t in fig.data if t.visible not in (False,'legendonly')]
    legend=[t for t in traces if t.showlegend is not False and t.name]
    if fig.layout.showlegend is False:legend=[]
    longest=max((len(t.name or '') for t in legend),default=0)
    is_gdi=(fig.layout.meta or {}).get('module')=='gdi' or any(isinstance(t.meta,dict) and t.meta.get('module')=='gdi' for t in traces)
    # легенда занимает всю ширину рисунка: число колонок — сколько самых длинных подписей помещается в строку
    lfont=(6.5 if compact else 7)*k
    char_mm=lfont*.5*25.4/72
    avail_mm=width_mm*.94
    wrap_at=max(18,int(avail_mm/char_mm)-8)
    names=[(t.name or '') for t in legend]
    widest=max((min(len(n),wrap_at) for n in names),default=0)
    entry_mm=widest*char_mm+(1.6+.8+1.2)*lfont*25.4/72
    ncols=max(1,min(len(legend) or 1,int(avail_mm/entry_mm)))
    legend_rows=int(np.ceil(len(legend)/ncols))
    if height_mm:pass
    elif is_gdi:height_mm=width_mm*.72+max(0,legend_rows-1)*5*k
    else:height_mm=width_mm*.68+max(0,legend_rows-2)*(9 if longest>=wrap_at else 5)*k
    if fmt=='png' and width_mm*height_mm*(dpi/25.4)**2>90_000_000:raise ValueError('Слишком большой PNG. Уменьшите ширину или DPI.')
    with LOCK,plt.rc_context({'font.family':family_for(font,fmt),'font.size':base,'svg.fonttype':'none','pdf.fonttype':42}):
        f,ax=plt.subplots(figsize=(width_mm/25.4,height_mm/25.4),layout='constrained')
        try:
            # правые шкалы по порядку: y2 у графика, y3 — снаружи от неё (1,12), дальше по 0,12
            rights={}
            for name in ('y2','y3','y4','y5'):
                if any(t.yaxis==name for t in traces):
                    rights[name]=ax.twinx()
                    if name!='y2':rights[name].spines['right'].set_position(('axes',1+.12*(int(name[1])-2)));rights[name].spines['right'].set_visible(True)
                    shade=getattr(fig.layout,'yaxis'+name[1:]).tickfont.color if getattr(fig.layout,'yaxis'+name[1:]).showline else None
                    if shade:rights[name].tick_params(axis='y',colors=shade);rights[name].spines['right'].set_color(shade);rights[name].yaxis.label.set_color(shade)
            secondary=rights.get('y2')
            bars=[t for t in traces if t.type=='bar'];boxes=[t for t in traces if t.type=='box'];categories=[];date_axis=fig.layout.xaxis.type=='date'
            numeric_bars=bool(bars) and fig.layout.xaxis.type=='linear'
            if (bars or boxes) and not date_axis and not numeric_bars:
                categories=list(fig.layout.xaxis.categoryarray or [])
                if not categories:categories=list(dict.fromkeys(str(x) for t in (bars or boxes) for x in (t.x if t.x is not None else [t.name])))
            cat_stack={};combo_bars=Bars([t for t in bars if is_combo(t)]);combo_areas=Areas();bar_values=[]
            layered=any(is_back(t) for t in traces) and not excel;overlays={};bases={};names=Names()
            categorical_y = {name: list(layout.categoryarray) for name, layout in [
                ('y', fig.layout.yaxis), *((name, getattr(fig.layout, 'yaxis' + name[1:])) for name in rights)
            ] if layout.type == 'category' and layout.categoryarray}
            y_positions = {name: {str(label): i for i, label in enumerate(labels)} for name, labels in categorical_y.items()}
            for t in traces:
                target=rights.get(t.yaxis,ax)
                sid=names.series(t.name);part={'series':sid,'axis':t.yaxis if t.yaxis in rights else 'y'}      # элемент сцены
                base_axes=target
                if layered and is_combo(t) and not is_back(t):target=overlays.setdefault(id(target),overlay(ax));bases[id(target)]=base_axes      # линии и точки — над столбцами и областями
                x = list(decode_arrays(t.x)) if t.x is not None else []
                values = decode_arrays(t.y) if t.y is not None else []
                positions = y_positions.get(t.yaxis or 'y')
                y = np.asarray([positions.get(str(value), np.nan) for value in values] if positions is not None else values, dtype=float)
                label=mpl_text(t.name) if t.showlegend is not False else '_nolegend_'
                if t.type=='box':
                    bi=next(i for i,b in enumerate(boxes) if b is t)
                    category=str(t.x[0]) if t.x is not None and len(t.x) else str(t.name)
                    pos=categories.index(category);peers=[b for b in boxes if str(b.x[0] if b.x is not None and len(b.x) else b.name)==category]
                    pi=next(i for i,b in enumerate(peers) if b is t);width=.7/max(1,len(peers));position=pos-.35+width/2+pi*width
                    result=target.boxplot([y[np.isfinite(y)]],positions=[position],widths=width*.9,patch_artist=True,manage_ticks=False,showfliers=t.boxpoints is not False,whis=1.5)
                    color=t.marker.color or '#2563eb'
                    for patch in result['boxes']:patch.set_facecolor(color);patch.set_alpha(.7);mark(patch,'series:'+sid,**part)
                    if label!='_nolegend_':result['boxes'][0].set_label(label)
                elif t.type=='bar' and is_combo(t):
                    for bar in combo_bars.draw(target,t,x,y,label,decode_arrays(t.marker.color),date_axis):mark(bar,'series:'+sid,**part)
                elif t.type=='bar':
                    bi=next(i for i,b in enumerate(bars) if b is t);w=.8/max(1,len(bars))
                    bar_scale,bar_kw=bar_look(t)      # общий стиль столбцов (atlas/chart_format.py, fmt_all)
                    if date_axis:
                        from matplotlib.dates import date2num
                        pos=date2num(pd.to_datetime(x).to_pydatetime())
                    elif numeric_bars:
                        pos=np.asarray(x,dtype=float);raw_width=decode_arrays(t.width)
                        widths=np.asarray(raw_width,dtype=float) if raw_width is not None else np.full(len(pos),.8)
                        w=widths/max(1,len(bars))
                    else:pos=np.array([categories.index(str(v)) for v in x],dtype=float)
                    if isinstance(t.meta,dict) and t.meta.get('cat_stack') and not date_axis and not numeric_bars:
                        under=cat_stack.setdefault(t.meta["cat_stack"],{});below=np.array([under.get(p,0.0) for p in pos]);top=np.nan_to_num(np.asarray(y,dtype=float))
                        drawn=target.bar(pos,top,width=.8*bar_scale,bottom=below,label=label,color=decode_arrays(t.marker.color),**bar_kw)
                        for p,v in zip(pos,top):under[p]=under.get(p,0.0)+v
                    else:drawn=target.bar(pos-(widths/2 if numeric_bars else .4)+w/2+bi*w,y,width=w*bar_scale,label=label,color=decode_arrays(t.marker.color),**bar_kw)
                    for bar in drawn:bar._own=set(t.meta.get('own',())) if isinstance(t.meta,dict) else set();mark(bar,'series:'+sid,**part)     # ручной цвет столбцов: вид Excel его не перекрашивает
                    if isinstance(t.meta,dict) and t.meta.get('hatch'):
                        from .export_style import HATCH_MPL
                        for bar in drawn:bar.set_hatch(HATCH_MPL.get(t.meta['hatch'],'//'));bar.set_edgecolor(t.meta.get('hatch_color') or '#000000');bar.set_linewidth(0)     # штриховка для чёрно-белой печати
                    if isinstance(t.meta,dict) and t.meta.get('value_labels'):bar_values.append((target,drawn,y,t.meta,x,sid))
                else:
                    # Plotly JSON serializes dates to strings. Preserve calendar spacing.
                    if x and (date_axis or isinstance(x[0],(pd.Timestamp,np.datetime64,datetime.datetime,datetime.date)) or isinstance(x[0],str) and re.match(r'^\d{4}-\d{2}-\d{2}',x[0])):
                        x=pd.to_datetime(x,errors='raise').to_pydatetime();date_axis=True
                    dash={'solid':'-','dash':'--','dot':':','dashdot':'-.','longdash':'--'}.get(t.line.dash,'-')
                    mode=t.mode or 'lines';color=t.line.color or t.marker.color or '#2563eb'
                    symbol=t.marker.symbol or 'circle';hollow='open' in str(symbol)
                    marker={'square':'s','diamond':'D','triangle-up':'^','cross':'+','x':'x','star':'*'}.get(str(symbol).replace('-open',''),'o') if 'markers' in mode else None
                    edge=t.marker.line.color or color
                    face='white' if hollow else t.marker.color or color
                    own=set(t.meta.get('own',())) if isinstance(t.meta,dict) else set()      # задано в «Оформлении графиков» (atlas/chart_format.py)
                    msize=t.marker.size if isinstance(t.marker.size,(int,float)) else None
                    twidth=t.line.width if isinstance(t.line.width,(int,float)) and t.line.width>0 else None
                    meta=t.meta if is_combo(t) else {};fill=bool(meta.get('fill'));line_off=fill and t.line.width==0;stepped=bool(meta.get('step'))
                    if fill:
                        upper=combo_areas.lower(t,len(y));lower=upper;upper=lower+np.nan_to_num(y);combo_areas.remember(t,upper)
                        area=target.fill_between(x,lower,upper,where=np.isfinite(y),step='post' if stepped else None,color=color,alpha=meta.get('alpha',.6),linewidth=0,zorder=1.5,label=label if line_off else '_nolegend_')
                        y=np.where(np.isfinite(y),upper,np.nan);mark(area,'series:'+sid,**part)
                        if line_off:mode=mode.replace('lines','')
                    ln,=target.plot(x,y,label=label,color=color,linestyle=dash if 'lines' in mode else 'None',marker=marker,drawstyle='steps-post' if stepped else 'default',
                        markerfacecolor=face,markeredgecolor=edge,markeredgewidth=t.marker.line.width or .7,
                        markersize=msize/2 if msize and 'size' in own else 3,linewidth=twidth if twidth and 'width' in own else 1.2,
                        alpha=t.opacity if 'alpha' in own and isinstance(t.opacity,(int,float)) else None)
                    ln._own=own;mark(ln,'series:'+sid,**part)
                    if isinstance(t.meta,dict) and t.meta.get('value_labels'):point_labels(target,x,np.asarray(y,dtype=float),family_for('times'),max(5,base*.85),t.meta,sid)
                    if target is not base_axes:ghost(base_axes,x,y)
            for target,drawn,y,opts,keys,sid in bar_values:value_labels(target,drawn,y,family_for('times'),max(5,base*.85),opts,keys,sid)
            if (bars or boxes) and not date_axis and not numeric_bars:ax.set_xticks(range(len(categories)),category_labels(categories,((fig.layout.meta or {}).get('style') or {}).get('axes',{}).get('x') if isinstance(fig.layout.meta,dict) else None),rotation=20 if len(categories)>8 else 0)
            title=mpl_text(fig.layout.title.text or '')
            fo=(fig.layout.meta or {}).get('format',{}) if isinstance(fig.layout.meta,dict) else {}
            if fo.get('title')=='hide':title=''
            if compact:ax.set_title(fit_title(f,title,8.5*k*1.1),loc='center',fontsize=8.5*k,fontweight='bold',pad=5)
            else:ax.set_title(fit_title(f,title,12*k),loc='left',fontsize=12*k,pad=14)
            ax.set_xlabel(mpl_text(fig.layout.xaxis.title.text));ax.set_ylabel(mpl_text(fig.layout.yaxis.title.text))
            if fig.layout.xaxis.autorange=='reversed' and not date_axis:ax.invert_xaxis()
            if fig.layout.yaxis.autorange=='reversed':ax.invert_yaxis()
            for name,twin in rights.items():
                twin.set_ylabel(mpl_text(getattr(fig.layout,'yaxis'+name[1:]).title.text))
                if getattr(fig.layout,'yaxis'+name[1:]).autorange=='reversed':twin.invert_yaxis()
                twin.grid(False);twin.spines['top'].set_visible(False)
            if not date_axis and isinstance(fig.layout.xaxis.dtick,(int,float)) and fig.layout.xaxis.dtick>0:
                lo,hi=ax.get_xlim();step=fig.layout.xaxis.dtick
                if (hi-lo)/step<=150:ax.xaxis.set_major_locator(MultipleLocator(step, offset=(fig.layout.xaxis.tick0 or 0) % step))
                ax.xaxis.set_major_formatter(ru_tick('.0f' if step>=1 and float(step).is_integer() else '.10g'))      # дробный шаг (2,5; 0,25) — со своими знаками, как на экране
            if isinstance(fig.layout.yaxis.dtick,(int,float)) and fig.layout.yaxis.dtick>0:
                lo,hi=ax.get_ylim();step=fig.layout.yaxis.dtick
                if (hi-lo)/step<=150:ax.yaxis.set_major_locator(MultipleLocator(step))
            if fig.layout.yaxis.rangemode=='tozero':ax.set_ylim(bottom=0)
            for band in (fig.layout.meta or {}).get('bands',()) if isinstance(fig.layout.meta,dict) else ():      # годы под столбцами: серая/белая подложка и подпись над графиком
                lo_x,hi_x=band['first']-.5,band['last']+.5
                if band.get('shaded'):ax.axvspan(lo_x,hi_x,color='#ededed',zorder=0,lw=0)
                ax.text((lo_x+hi_x)/2,.985,band['label'],transform=ax.get_xaxis_transform(),ha='center',va='top',fontsize=10,fontweight='bold')
            if fig.layout.xaxis.rangemode=='tozero' and not date_axis:ax.set_xlim(left=0)
            for axis,layout in [(ax.xaxis,fig.layout.xaxis),(ax.yaxis,fig.layout.yaxis)]:
                axis.grid(layout.showgrid is not False,color='#e4e9ef',linewidth=.7)
            if fig.layout.xaxis.range is not None:ax.set_xlim(*fig.layout.xaxis.range)
            if fig.layout.yaxis.range is not None:ax.set_ylim(*fig.layout.yaxis.range)
            # две оси Y выровнены в Plotly-описании: одинаковое число делений строго друг напротив друга
            for target,layout in [(ax,fig.layout.yaxis)]+[(twin,getattr(fig.layout,'yaxis'+name[1:])) for name,twin in rights.items()]:
                if target is not None and layout.range is not None and layout.dtick and layout.tick0 is not None:
                    a,b=layout.range;target.set_ylim(a,b)
                    from matplotlib.ticker import FixedLocator
                    target.yaxis.set_major_locator(FixedLocator([layout.tick0+i*layout.dtick for i in range(int(round(abs(b-a)/layout.dtick))+1)]))
            for name,twin in rights.items():
                if getattr(fig.layout,'yaxis'+name[1:]).range is not None:twin.set_ylim(*getattr(fig.layout,'yaxis'+name[1:]).range)
            ax.set_axisbelow(True);ax.spines[['top','right']].set_visible(False)
            if excel:excel_finish(f,ax,secondary,title,k,date_axis,bool(bars or boxes) and not numeric_bars)     # до легенды: её значки копируют цвета рядов
            if fo.get('legend')=='hide':legend=[]
            if legend:
                handles,labels=ax.get_legend_handles_labels()
                for extra in [*rights.values(),*overlays.values()]:
                    h,l=extra.get_legend_handles_labels();handles+=h;labels+=l
                handles,labels=sort_legend(handles,labels)
                if not compact:labels=['\n'.join(textwrap.wrap(str(v),width=wrap_at)) for v in labels]
                if handles:
                    columns=((fig.layout.meta or {}).get('style') or {}).get('chart',{}).get('legend_columns') if isinstance(fig.layout.meta,dict) else None
                    where={'top':'outside upper center','right':'outside center right','left':'outside center left'}.get(fo.get('legend'),'outside lower center')
                    f.legend(handles,labels,loc=where,ncol=1 if where.endswith(('right','left')) else int(columns) if columns else ncols,fontsize=(9 if excel else 6.5 if compact else 7)*k,frameon=False,columnspacing=1.2,handlelength=1.6,labelcolor=XL_TEXT if excel else None)
            if compact:
                from matplotlib.ticker import MaxNLocator
                for name,target in (('x',ax),('y',ax),*rights.items()):
                    axis=target.xaxis if name=='x' else target.yaxis
                    layout=getattr(fig.layout,'xaxis' if name=='x' else 'yaxis'+name[1:])
                    if (name=='x' and date_axis) or (layout.range is not None and layout.dtick and layout.tick0 is not None):continue
                    axis.set_major_locator(MaxNLocator(nbins=6 if width_mm>=120 else 5,steps=[1,2,2.5,5,10]));axis.set_major_formatter(ru_tick('.10g'))
                if not excel:ax.grid(True,color='#c9ced6',linewidth=.5,linestyle='--');ax.tick_params(length=2.5,pad=2)
            if date_axis:
                ax.xaxis.set_major_locator(AutoDateLocator(minticks=3,maxticks=5 if compact else 7));ax.xaxis.set_major_formatter(DateFormatter('%m.%Y'))
            if fo.get('axes'):manual_axes(ax,secondary,fo['axes'],date_axis,bool(bars or boxes) and not numeric_bars)
            if fo.get('angle') not in (None,'auto'):x_labels(ax,float(fo['angle']),width_mm,base,date_axis,not (fo.get('axes') or {}).get('x',{}).get('major'),bool(bars or boxes) and not numeric_bars)
            group_default_ticks(ax.xaxis,ax.yaxis,*(t.yaxis for t in rights.values()))
            if isinstance(fig.layout.meta,dict) and fig.layout.meta.get('style'):
                from .export_style import apply_style
                apply_style(f,ax,rights,fig.layout.meta['style'],title,k,base,date_axis)      # ручное оформление конструктора: последнее слово за инженером
            for name, labels in categorical_y.items():
                target = rights.get(name, ax)
                target.set_yticks(range(len(labels)), [mpl_text(label) for label in labels])
                limits = (-.5, len(labels) - .5)
                target.set_ylim(*(limits[::-1] if target.yaxis_inverted() else limits))
            from ..modules.response import EXCESS_AXIS_LABEL
            for name, target in [('y', ax), *rights.items()]:
                layout = getattr(fig.layout, 'yaxis' if name == 'y' else 'yaxis' + name[1:])
                if (fig.layout.meta or {}).get('surface_axis') == name or layout.title.text == EXCESS_AXIS_LABEL:
                    spec = ((fig.layout.meta or {}).get('style') or {}).get('axes', {}).get(name, {})
                    _surface_axis(target, name, spec, base, fig.data)
            for top in overlays.values():sync(bases[id(top)],top)
            moves=((fig.layout.meta.get('style') or {}).get('chart') or {}).get('elements') if isinstance(fig.layout.meta,dict) else None
            missing=[]
            if moves:      # ручное положение элементов: расстановка делается один раз и замирает, сдвигается только названное инженером
                f.set_dpi(dpi);f.canvas.draw();f.set_layout_engine('none')
                missing=place(f,{'y':ax,**rights},moves)
            if scene is not None and fmt=='png':f.set_dpi(dpi)      # рамки сцены — при том же разрешении, что и файл
            buf=io.BytesIO();f.savefig(buf,format=fmt,dpi=dpi)
            if scene is not None:      # после сохранения: файл от сцены не зависит; у PNG сцена — ровно сохранённый рисунок
                if fmt!='png':f.set_dpi(dpi);f.canvas.draw()      # вектор рисовал другой движок: расстановка для рамок — отдельной отрисовкой
                scene.extend(collect(f,{'y':ax,**rights}));scene.extend(unplaced(missing))
            return buf.getvalue()
        finally:plt.close(f)


def export_zip(charts,tables,formats=('svg','pdf'),dpi=300,width_mm=220,metadata=None,progress=None):
    buffer=io.BytesIO()
    with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as z:
        for i,(name,fig) in enumerate(charts.items()):
            for fmt in formats: z.writestr(f'charts/{i+1:03}_{safe_name(name)}.{fmt}',figure_bytes(fig,fmt,dpi,width_mm))
            if progress: progress((i+1)/max(1,len(charts)))
        for i,(name,df) in enumerate(tables.items()): z.writestr(f'tables/{i+1:03}_{safe_name(name)}.csv',csv_bytes(df))
        if tables:
            if any(len(d)>1_048_575 for d in tables.values()):
                z.writestr('XLSX_LIMIT.txt','Таблица больше лимита строк Excel. Полные данные сохранены в CSV.')
            else: z.writestr('results.xlsx',xlsx_bytes(tables))
        z.writestr('parameters.json',json.dumps(metadata or {},ensure_ascii=False,indent=2,default=str))
    return buffer.getvalue()

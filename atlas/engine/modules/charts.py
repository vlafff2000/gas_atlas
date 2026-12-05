import numpy as np
import pandas as pd
import plotly.graph_objects as go
import colorsys
from atlas.engine.core.config import COLORS, ordered
from atlas.engine.core.exclusions import point_id
from .response import EXCESS_AXIS_LABEL, EXCESS_COLOR, EXCESS_LABEL, WELLHEAD_COLOR, WELLHEAD_LABEL, chart_fields, has_values, display_values, surface_transitions
from .production import curve_data, averages, period_colors
from .gdi import KEYS, analyze_study, prepare, free_flow
from atlas.engine.core.performance import cached_chart

DASH=['solid','dash','dot','dashdot','longdash']

def well_colors(wells):
    colors={}
    for i,well in enumerate(ordered(wells)):
        if i<len(COLORS):color=COLORS[i]
        else:
            rgb=colorsys.hls_to_rgb(((i-len(COLORS))*.61803398875+.08)%1,.40,.68)
            color='#'+''.join('{:02x}'.format(int(v*255)) for v in rgb)
        colors[well]=color
    return colors

def group_palette(groups):
    """Цвета групп: сквозные для всех программ (atlas/group_colors.py), одна группа — один цвет на любом графике."""
    from atlas.group_colors import colors_for
    return colors_for(ordered(groups))

def base(title,x,y):
    fig=go.Figure()
    fig.update_layout(template='plotly_white',title={'text':title,'font':{'size':19}},
        font={'family':'Segoe UI, Arial, sans-serif','size':13,'color':'#203c48'},
        margin={'l':65,'r':35,'t':65,'b':85},height=530,
        paper_bgcolor='white',plot_bgcolor='white',xaxis_title=x,yaxis_title=y,
        hovermode='closest',legend={'orientation':'h','y':-.23,'x':0,'font':{'size':11}},
        separators=', ',uirevision=title)
    fig.update_xaxes(gridcolor='#edf1f2',zerolinecolor='#bacbd0')
    fig.update_yaxes(gridcolor='#edf1f2',zerolinecolor='#bacbd0')
    return fig

def decimate(d,column,limit=5000):
    if len(d)<=limit: return d
    if limit<4:limit=4
    indices={0,len(d)-1};vals=d[column].to_numpy(dtype=float)
    # Preserve a gap as well as extrema; an excluded observation must not become a zero.
    for chunk in np.array_split(np.arange(len(d)),max(1,limit//3-1)):
        finite=chunk[np.isfinite(vals[chunk])];missing=chunk[~np.isfinite(vals[chunk])]
        if len(finite):indices.update([int(finite[np.argmin(vals[finite])]),int(finite[np.argmax(vals[finite])])])
        if len(missing):indices.add(int(missing[0]))
    return d.iloc[sorted(indices)]

@cached_chart
def production_curve(df,kind,ps,wells,xmode='cumulative',title=None,interactive=True,editable=False,point_budget=20000):
    fig=base(title or well_title(wells),
        'Накопленный объем объекта, млн м³' if xmode=='cumulative' else 'Дата','Суточный расход, тыс. м³/сут')
    d=curve_data(df,kind,ps,wells);colors=period_colors(df,kind);palette=well_colors(wells)
    fig.update_layout(meta={'module':'production','wells':list(wells),'periods':list(ps),'kind':kind})
    if d.empty:return fig
    groups=d.groupby(['well','period'],sort=False)
    limit=min(5000,max(4,point_budget//max(1,groups.ngroups))) if point_budget else 5000
    for (well,p),g in groups:
        if interactive:g=decimate(g,'q',limit)
        identifiers=g['_point_id'].where(~g.missing,'')
        custom=np.column_stack([identifiers,g.date.dt.strftime('%d.%m.%Y'),g.cumulative,
            g.missing.map({True:'Нет записи: показан 0',False:'Измерение'}),g.file,g.sheet,g['_row']])
        trace=go.Scattergl if interactive and len(d)>10000 else go.Scatter
        fig.add_trace(trace(x=g.cumulative if xmode=='cumulative' else g.date,y=g.q,
            name=str(p) if len(wells)==1 else f'№ {well} · {p}',mode='lines+markers' if editable else 'lines',
            line={'color':palette[well] if len(ps)==1 else colors[p],'width':2,'dash':'solid' if len(ps)==1 else DASH[wells.index(well)%len(DASH)]},marker={'size':6},
            meta={'module':'production','selectable':True},customdata=custom,connectgaps=False,
            hovertemplate=f'<b>Скважина {well} · {p}</b><br>Дата: %{{customdata[1]}}<br>Суточный расход: %{{y:.2f}} тыс. м³/сут<br>Накопленный: %{{customdata[2]:.2f}} млн м³<br>%{{customdata[3]}}<br>%{{customdata[4]}} / %{{customdata[5]}} / строка %{{customdata[6]}}<extra></extra>'))
    fig.update_yaxes(rangemode='tozero')
    if xmode!='cumulative':fig.update_xaxes(type='date')
    if xmode=='cumulative':
        maximum=float(d.cumulative.max())
        step=1000 if maximum>=1000 else 100 if maximum>=300 else 50 if maximum>=150 else 20 if maximum>=60 else 10 if maximum>=30 else 5 if maximum>=15 else 1 if maximum>=3 else None
        fig.update_xaxes(dtick=step,tickformat=',.0f' if maximum>=3 else '.2f',rangemode='tozero')
    return fig

@cached_chart
def histogram(df,kind,ps,wells,axis='well',title=None):
    fig=base(title or well_title(wells),'Скважина' if axis=='well' else 'Период','Средний расход, тыс. м³/сут')
    data=averages(df,kind,ps,wells);colors=period_colors(df,kind)
    fig.update_layout(meta={'module':'production','wells':list(wells),'periods':list(ps),'kind':kind,'histogram':True})
    if data.empty:return fig
    for i,key in enumerate(ps if axis=='well' else wells):
        d=data[data.period.eq(key)] if axis=='well' else data[data.well.eq(key)]
        order=wells if axis=='well' else ps
        d=d.set_index('well' if axis=='well' else 'period').reindex(order).reset_index()
        custom=np.column_stack([d.active,d.zero,d.volume])
        fig.add_trace(go.Bar(x=d.iloc[:,0].astype(str),y=d.value,name=('Средний расход' if len(wells)==1 and axis=='period' else str(key)),marker_color=colors.get(key,COLORS[i%len(COLORS)]),
            customdata=custom,meta={'selectable':False},
            hovertemplate='%{x}<br>Средний: %{y:.2f} тыс. м³/сут<br>Активных дней: %{customdata[0]}<br>Нулевых записей: %{customdata[1]}<br>Объем: %{customdata[2]:.3f} млн м³<extra>%{fullData.name}</extra>'))
    fig.update_layout(barmode='group');fig.update_xaxes(type='category',categoryorder='array',categoryarray=wells if axis=='well' else ps)
    return fig

KRS_PAIR={'before':('до КРС','#d62728'),'after':('после КРС','#2ca02c')}   # ИД двух исследований: красный — до ремонта, зелёный — после

def pair_role(date,pair):
    """Роль даты исследования в паре «до КРС / после КРС» (``pair`` — две даты); не из пары — None."""
    if not pair:return None
    t=pd.Timestamp(date)
    return 'before' if t==pd.Timestamp(pair[0]) else 'after' if t==pd.Timestamp(pair[1]) else None

@cached_chart
def gdi_chart(df,well,threshold=.95,orientation='standard',curves=True,db_curves=True,crosshair=True,raw_df=None,show_excluded=True,pair=None):
    swapped=orientation=='swapped';linear=orientation=='linear'
    fig=base(well_title([well]),
        'ΔP²' if swapped else 'Q, тыс. м³/сут','Q, тыс. м³/сут' if swapped else 'ΔP²/Q' if linear else 'ΔP²')
    d=prepare(df);d=d[d.well.eq(well)]
    if pair:d=d[d.date.map(lambda x:pair_role(x,pair) is not None)]      # только два исследования пары
    if linear:d=d[d.q>0]
    q_well=float(d.q[d.dp2.notna()].max()) if d.dp2.notna().any() and d.q[d.dp2.notna()].notna().any() else 0.
    ds=sorted(d.date.unique(),reverse=True);palette={date:COLORS[i%len(COLORS)] for i,date in enumerate(ds)}
    for i,(key,g) in enumerate(d.sort_values(['date','method','study'],kind='stable').groupby(KEYS,sort=False,dropna=False)):
        _,date,method,study=key;role=pair_role(date,pair);color=KRS_PAIR[role][1] if role else palette[date];r=analyze_study(g,threshold)
        label=(KRS_PAIR[role][0]+' · ' if role else '')+date.strftime('%d.%m.%Y')+(' · '+method if method else '')+(' · '+study if study else '')
        ids=g['_point_id'] if '_point_id' in g else pd.Series('',index=g.index)
        if r['by_coef']:
            # Без замеров давлений: рисуется только кривая по a и b БД (как в разделе ГДИ), точек нет — пустой записи в легенде не будет.
            qmax=float(g.q.max()) if g.q.notna().any() else (q_well or free_flow(r['a'],r['b'],r['p_res']) or 0.)
            if not qmax or not np.isfinite(qmax):continue
            q=np.linspace(0,qmax*1.05,240);a,b=r['a'],r['b'];y=a+b*q if linear else a*q+b*q*q
            fig.add_trace(go.Scatter(x=y if swapped else q,y=q if swapped else y,mode='lines',name=label+' · по коэффициентам',legendgroup=label,
                line={'color':color,'width':1.8,'dash':'dashdot'},customdata=np.column_stack([q,y]),meta={'module':'gdi','selectable':False},
                hovertemplate=label+f' · без замеров давлений<br>a = {a:.6g}<br>b = {b:.6g}'+'<br>Q: %{customdata[0]:.3f} тыс. м³/сут<br>ΔP²: %{customdata[1]:.3f}<extra></extra>'))
            continue
        if not (g.q.notna()&g.dp2.notna()).any():continue      # ни точек, ни коэффициентов: запись в легенде без изображения не нужна
        fig.add_trace(go.Scatter(x=g.dp2 if swapped else g.q,y=g.q if swapped else (g.dp2/g.q if linear else g.dp2),mode='markers',name=label,legendgroup=label,
            marker={'color':color,'size':9,'symbol':['circle','square','diamond','triangle-up'][i%4]},
            meta={'module':'gdi','selectable':True},customdata=np.column_stack([ids,g.q,g.dp2]),
            hovertemplate=label+'<br>Q: %{customdata[1]:.3f} тыс. м³/сут<br>ΔP²: %{customdata[2]:.3f}<extra></extra>'))
        q=np.linspace(0,max(float(g.q.max()),1)*1.05,240)
        for show,a,b,r2,suffix,dash in [(curves,r['a_calc'],r['b_calc'],r['r2_calc'],'расчет','solid'),
                                      (db_curves,r['a_db'],r['b_db'],r['r2_db'],'БД','dash')]:
            if not show or a is None or b is None:continue
            y=a+b*q if linear else a*q+b*q*q
            hover=label+f' · {suffix}<br>a = {a:.6g}<br>b = {b:.6g}'
            if r2 is not None:hover+=f'<br>R² = {r2:.4f}'
            hover+='<br>Q: %{customdata[0]:.3f} тыс. м³/сут<br>ΔP²: %{customdata[1]:.3f}<extra></extra>'
            fig.add_trace(go.Scatter(x=y if swapped else q,y=q if swapped else y,mode='lines',
                name=label+' · '+suffix,legendgroup=label,showlegend=False,line={'color':color,'width':1.8,'dash':dash},
                customdata=np.column_stack([q,y]),meta={'module':'gdi','selectable':False},hovertemplate=hover))
    fig.update_layout(showlegend=True,meta={'module':'gdi','wells':[well]},height=600,margin={'l':65,'r':30,'t':55,'b':55},
        legend={'orientation':'h','y':-.13,'x':0,'yanchor':'top','font':{'size':10},'groupclick':'togglegroup'})
    if show_excluded and raw_df is not None and '_point_id' in raw_df:
        excluded=raw_df[raw_df.well.eq(well)&~raw_df['_point_id'].isin(df.get('_point_id',[]))]
        if linear:excluded=excluded[excluded.q>0]
        if not excluded.empty:
            fig.add_trace(go.Scatter(x=excluded.dp2 if swapped else excluded.q,y=excluded.q if swapped else (excluded.dp2/excluded.q if linear else excluded.dp2),mode='markers',name='Исключенные точки',
                marker={'size':10,'color':'#969da5','symbol':'circle-open','line':{'width':2}},meta={'module':'gdi','selectable':False},
                hovertemplate='Исключено из расчета<br>X: %{x:.3f}<br>Y: %{y:.3f}<extra></extra>'))
    fig.update_xaxes(rangemode='tozero');fig.update_yaxes(rangemode='tozero')
    if crosshair:
        fig.update_xaxes(showspikes=True,spikemode='across+toaxis',spikesnap='hovered data',spikedash='dot',spikecolor='#637782',spikethickness=1)
        fig.update_yaxes(showspikes=True,spikemode='across+toaxis',spikesnap='hovered data',spikedash='dot',spikecolor='#637782',spikethickness=1)
        fig.update_layout(hoverdistance=30,spikedistance=-1)
    return fig

def season_title(well,kind,periods):
    """«Производительность скважины № 540 в сезон отбора 2025-2026» (закачка — «в сезон закачки 2025»)."""
    base=f'Производительность скважины № {well}'
    if not periods:return base
    word='закачки' if kind=='injection' else 'отбора'
    return f'{base} в {"сезон" if len(periods)==1 else "сезоны"} {word} '+', '.join(map(str,periods))

def well_title(wells,group=None):
    if len(wells)==1:return 'Скважина №'+str(wells[0])
    if group:return 'Группа '+str(group)
    return 'Скважины №'+', '.join(map(str,wells))


def style_figure(figure,style=None,copy_figure=True):
    style=style or {};fig=go.Figure(figure) if copy_figure else figure
    fig.update_layout(showlegend=style.get('legend',True))
    fig.update_xaxes(showgrid=style.get('grid',True))
    fig.update_yaxes(showgrid=style.get('grid',True))
    if 'yaxis2' in fig.layout and fig.layout.yaxis2.overlaying:fig.layout.yaxis2.showgrid=False
    if not style.get('points',True):
        for trace in fig.data:
            if trace.type=='bar':continue
            if 'markers' in (trace.mode or ''):
                if 'lines' in trace.mode:trace.mode='lines'
                else:trace.visible=False
    # A study still needs one legend item when measured markers are hidden.
    if not style.get('points',True):
        visible_groups=set(t.legendgroup for t in fig.data if t.visible is not False and t.showlegend is not False)
        for trace in fig.data:
            if isinstance(trace.meta,dict) and trace.meta.get('module')=='gdi' and trace.visible is not False and trace.legendgroup and trace.legendgroup not in visible_groups:
                trace.showlegend=True;trace.name=trace.legendgroup;visible_groups.add(trace.legendgroup)
    return fig


# Две шкалы Y графика реагирования: доля высоты поля (снизу вверх), которую занимает кривая давления и кривая уровня,
# и допуск — в этих пределах кривая может сдвинуться, когда границы шкал подбираются «круглыми» (по 5 одинаковых делений).
# «below» — уровень отдельной полосой ниже давлений, «above» — выше; «auto» — выбирается по данным (см. ``auto_band``);
# «overlay» — обе шкалы на всю высоту, как раньше (5.8).
LEVEL_BANDS={'below':((.36,.96),(.04,.46)),'above':((.04,.64),(.54,.96))}
BAND_LIMITS={'below':((.30,.98),(.02,.50)),'above':((.02,.70),(.50,.98))}
TICKS=5
PRESSURE_MULTS=(1,2,5)           # шаг шкалы давления 1, 2, 5 · 10^k: основные деления кратны 5 или 10 (без 2,5 и 4)

def pressure_grids(step):
    """Сетки начала шкалы давления: сам шаг и его половина, если она тоже круглая (10 → 5, 20 → 10, но не 5 → 2,5); начало
    на сетке шага, поэтому подписи остаются круглыми (35, 45, 55 при шаге 10)."""
    return [g for g in (step,step/2) if round_step(g)]

def round_step(v):
    """Шаг вида 1, 2, 5 · 10^k."""
    m=v/10.0**np.floor(np.log10(v));return any(abs(m-x)<1e-9 for x in (1,2,5,10))

def auto_band(pressure,level):
    """«below» (уровень внизу) или «above» (вверху): уровень ставится туда, где давление в среднем дальше от края поля —
    давление высокое (выше середины своего размаха) → уровень уходит вниз, низкое → вверх."""
    p=np.asarray(pressure,dtype=float);p=p[np.isfinite(p)]
    if p.size<2 or p.max()<=p.min():return 'below'
    return 'below' if float(p.mean())>=(float(p.max())+float(p.min()))/2 else 'above'

def nice_axis(lo,hi,low,high,n=TICKS,lower=None,upper=None,mults=(1,2,2.5,4,5)):
    """Шкала из ``n`` равных делений с «круглым» шагом (1, 2, 2.5, 5 · 10^k) и началом на сетке шага или полушага, в которую
    данные ``lo…hi`` ложатся в доле ``low…high`` высоты. ``lower`` / ``upper`` — границы, за которые шкала не заходит (давление
    не бывает отрицательным: ``lower=0``); когда полоса не помещается в них, шкала прижимается к границе. ``None``, если не нашлось."""
    width=hi-lo if hi>lo else max(1.,abs(hi)*.1)
    if hi<=lo:lo,hi=lo-width/2,hi+width/2
    raw=width/(high-low)/n
    base=10.0**np.floor(np.log10(raw))
    steps=sorted(m*base*10**e for e in (0,1) for m in mults)
    for step in steps:
        if step<raw*(1-1e-9) or step>raw*4:continue
        length=step*n
        first,last=hi-high*length,lo-low*length             # допустимое начало шкалы
        if lower is not None:first=max(first,lower)
        if upper is not None:last=min(last,upper-length)
        for grid in (pressure_grids(step) if mults==PRESSURE_MULTS else (step,step/2)):
            k=np.ceil(first/grid-1e-9)
            if k*grid<=last+1e-9:
                k=min(max(np.round((first+last)/2/grid),k),np.floor(last/grid+1e-9))     # середина допуска: данные не прижаты к краю поля
                return float(k*grid),float(k*grid+length)
    if lower is not None:                                   # прижато к границе: самый мелкий круглый шаг, в который помещаются данные
        for step in sorted(m*base*10**e for e in (-1,0,1,2) for m in (1,2,2.5,4,5)):
            if lower+n*step>=hi-1e-9:return float(lower),float(lower+n*step)
    if upper is not None:
        for step in sorted(m*base*10**e for e in (-1,0,1,2) for m in (1,2,2.5,4,5)):
            if upper-n*step<=lo+1e-9:return float(upper-n*step),float(upper)
    return None

def tight_axis(values,mults=PRESSURE_MULTS,lower=None):
    """Границы одной шкалы Y из 5 круглых делений: все значения внутри, пустого места не больше одного шага
    (давление 45–50 → шкала от 40, а не от 0). ``None``, если значений нет."""
    v=np.asarray(values,dtype=float);v=v[np.isfinite(v)]
    if not v.size:return None
    return nice_axis(float(v.min()),float(v.max()),.02,.98,lower=lower,mults=mults)

def zero_axis(lo,hi,n=TICKS):
    """Шкала для столбцов и областей: ноль на делении, ``n`` равных делений круглого шага (1, 2, 5 · 10^k), все значения внутри.
    ``lo`` / ``hi`` — наименьшее и наибольшее значения (стопки — суммы); ноль в шкалу входит всегда."""
    lo,hi=min(float(lo),0.),max(float(hi),0.)
    if hi==lo:hi=lo+1.
    step=10.0**np.floor(np.log10((hi-lo)/n))
    while True:
        for m in PRESSURE_MULTS+(10,):
            size=m*step;bottom=np.floor(lo/size+1e-9)*size
            if bottom+n*size>=hi-size*1e-9:return float(bottom),float(bottom+n*size)
        step*=10

def separated_ranges(pressure,level,band='below'):
    """Границы двух шкал Y так, чтобы кривые давления и уровня жидкости занимали разные полосы поля.
    ``pressure`` / ``level`` — значения кривых; возвращает ``((p_низ, p_верх), (l_верх, l_низ))`` — уровень по обратной шкале
    (глубже — ниже), либо ``None``, если разносить нечего или ``band`` не «below» / «above» / «auto». Деления «круглые»,
    когда это получается без выхода за допуск полосы; иначе границы точные."""
    p=np.asarray(pressure,dtype=float);l=np.asarray(level,dtype=float);p=p[np.isfinite(p)];l=l[np.isfinite(l)]
    if not p.size or not l.size:return None
    if band=='auto':band=auto_band(p,l)
    if band not in LEVEL_BANDS:return None
    (p_lo,p_hi),(l_lo,l_hi)=LEVEL_BANDS[band];(pl,ph),(ll,lh)=BAND_LIMITS[band]
    def span(values,width):
        lo,hi=float(values.min()),float(values.max())
        return (hi-lo if hi>lo else max(1.,abs(hi)*.1))/width,lo,hi
    sp,pmin,pmax=span(p,p_hi-p_lo);p_bottom=(pmin if pmax>pmin else pmin-(sp*(p_hi-p_lo))/2)-sp*p_lo
    sl,lmin,lmax=span(l,l_hi-l_lo);l_bottom=(lmax if lmax>lmin else lmax+(sl*(l_hi-l_lo))/2)+sl*l_lo
    exact_p,exact_l=(p_bottom,p_bottom+sp),(l_bottom-sl,l_bottom)
    nice_p=nice_axis(float(p.min()),float(p.max()),pl,ph,lower=0 if p.min()>=0 else None,mults=PRESSURE_MULTS)       # давление не бывает отрицательным
    nice_l=nice_axis(-float(l.max()),-float(l.min()),ll,lh)         # уровень растёт вниз: считаем по обратным значениям; запас шкалы за нулём подписан, как в образце
    return nice_p or exact_p,(-nice_l[1],-nice_l[0]) if nice_l else exact_l

RESPONSE_PRESSURE_LABELS = {
    'manometer': 'Давление (глубинный манометр)',
    'recalculated': 'Давление (пересчет)',
}


@cached_chart
def response_chart(df,working,metric='level',title=None,interactive=True,color_map=None,
                   object_pressure=None,manometer_wells=None,by_well=False,pressure_horizons=None,level_band='overlay',data_limits=False,gap_days=120):
    wells=ordered(df.well) if 'well' in df else []
    manometer=set(manometer_wells or [])
    pressure_horizons=set(pressure_horizons if pressure_horizons is not None else df.loc[df.pressure.notna(),'horizon'].unique() if 'pressure' in df else [])
    pressure_enabled=bool(set(df.horizon).intersection(pressure_horizons)) if not df.empty else False
    reference = None
    if pressure_enabled and metric in ('pressure', 'combined') and object_pressure is not None and not object_pressure.empty:
        reference = object_pressure if data_limits else object_pressure[object_pressure.date.between(df.date.min(), df.date.max())]
    metrics = chart_fields(df, metric)
    surface = any(field in metrics and has_values(df, field) for field in ('p_excess', 'p_wellhead'))
    pressure_axis = metric in ('pressure', 'combined') and pressure_enabled
    dual = pressure_axis and any(has_values(df, field) for field in ('level', 'p_excess', 'p_wellhead'))
    pressure_title = 'Пластовое давление, кгс/см²'
    surface_title = EXCESS_AXIS_LABEL if surface or dual else 'Уровень жидкости, м'
    fig=base(title or well_title(wells),'Дата',pressure_title if pressure_axis else surface_title)
    fig.update_layout(meta={'module':'response','wells':wells,'horizons':ordered(df.horizon) if 'horizon' in df else [],'metric':metric,
                            'surface_axis': ('y2' if dual else 'y') if (surface or dual) else None})
    fig.update_xaxes(type='date')
    if df.empty:return fig
    palette=color_map or well_colors(wells)
    legends=set()
    for (h,w),g in df.groupby(['horizon','well'],sort=True):
        semantic=by_well and h in pressure_horizons
        breaks,links=surface_transitions(g,metrics,manometer,gap_days)
        for field in metrics:
            if field not in g or not g[field].notna().any():continue
            data=g.sort_values('date').copy()
            data[field] = display_values(data, field, manometer)
            if not data[field].notna().any(): continue
            if interactive:data=decimate(data,field)
            ids=data['_point_id'].map(lambda value:point_id('response',value,field)) if '_point_id' in data else pd.Series('',index=data.index)
            if data_limits:
                # NaN остаётся разрывом линии, но это уже не доступный для выбора замер.
                ids = ids.where(data[field].notna(), '')
            unit='м' if field=='level' else 'кгс/см²'
            source = 'manometer' if w in manometer else 'recalculated'
            series_label = 'Уровень жидкости' if field == 'level' else RESPONSE_PRESSURE_LABELS[source]
            if field in ('p_excess', 'p_wellhead'):
                series_label = EXCESS_LABEL if field == 'p_excess' else WELLHEAD_LABEL
            suffix = series_label.lower()
            color=('#32BDA4' if field=='level' else '#8B5CF6' if w in manometer else '#2563EB') if semantic else palette[w]
            series_name = series_label if by_well and len(wells) == 1 else f'№ {w}'
            legend_key = (h, w, field) if by_well else w
            if field in ('p_excess', 'p_wellhead'):
                color = EXCESS_COLOR if field == 'p_excess' else WELLHEAD_COLOR
                series_name = series_label if len(wells) == 1 else f'{series_label} · № {w}'
                legend_key = (h, w, field) if by_well else (w, field)
            marker={'size':6,'symbol':{'level': 'circle', 'pressure': 'diamond', 'p_excess': 'square', 'p_wellhead': 'triangle-up'}[field],'color':color}
            if field=='level' and semantic:marker.update(color='white',line={'color':color,'width':1.8})
            x, y = data.date, data[field]
            if data_limits or interactive or field in ('p_excess', 'p_wellhead'):
                from atlas.modules.response import with_gaps
                x, y, ids, _ = with_gaps(x, y, ids.tolist(), [''] * len(data), gap_days, breaks.get(field, ()))
            fig.add_trace(go.Scatter(x=x,y=y,mode='lines+markers',
                name=series_name,
                legendgroup=('well_'+str(w)+'_'+field+'_'+h if by_well else 'well_'+str(w)+('_' + field if field in ('p_excess', 'p_wellhead') else '')),
                showlegend=legend_key not in legends,
                line={'color':color,'width':2,'dash':'solid'},marker=marker,
                yaxis='y2' if dual and field!='pressure' else 'y',connectgaps=False,
                customdata=np.column_stack([ids]),meta={'module':'response','metric':field,'selectable':True,
                                                           'response_format_label':series_label},
                hovertemplate=f'{h} · скв. {w} · {suffix}<br>Дата: %{{x|%d.%m.%Y}}<br>Значение: %{{y:.2f}} {unit}<extra></extra>'))
            legends.add(legend_key)
            for (source_field,target_field),segments in links.items():
                if source_field != field:continue
                xx,yy=[],[]
                for start,a,end,b in segments:xx.extend((start,end,end));yy.extend((a,b,np.nan))
                fig.add_trace(go.Scatter(x=xx,y=yy,mode='lines',name=series_name,showlegend=False,
                    legendgroup=('well_'+str(w)+'_'+field+'_'+h if by_well else 'well_'+str(w)+('_'+field if field in ('p_excess','p_wellhead') else '')),
                    line={'color':color,'width':2,'dash':'solid'},yaxis='y2' if dual else 'y',connectgaps=False,
                    meta={'module':'response','metric':field,'response_format_label':series_label,'response_transition':True},hoverinfo='skip'))
    if reference is not None and not reference.empty:
        data=reference.sort_values('date')
        if interactive:data=decimate(data,'pressure')
        if not data.empty:
            ids=data['_point_id'] if '_point_id' in data else pd.Series('',index=data.index)
            x,y=data.date,data.pressure
            if data_limits:
                from atlas.modules.response import with_gaps
                x,y,ids,_=with_gaps(data.date,data.pressure,ids.tolist(),['']*len(data),gap_days)
            fig.add_trace(go.Scatter(x=x,y=y,mode='lines+markers',name='Пластовое давление объекта',
                line={'color':'#DC3545','width':2,'dash':'solid'},marker={'size':5,'color':'#DC3545'},
                meta={'module':'object_pressure','metric':'pressure','selectable':'_point_id' in data},customdata=np.column_stack([ids]),
                hovertemplate='Пластовое давление объекта<br>%{x|%d.%m.%Y}<br>%{y:.2f} кгс/см²<extra></extra>'))
    if not pressure_axis:
        fig.update_layout(yaxis={'rangemode':'tozero'} if surface else {'autorange':'reversed'})
    if dual:
        fig.update_layout(yaxis={'autorange':True,'title':pressure_title},
            yaxis2={'title':surface_title,'overlaying':'y','side':'right','showgrid':False,'autorange':True,'rangemode':'tozero'},margin={'r':85})
        apart=separated_ranges([v for t in fig.data if t.yaxis!='y2' for v in np.asarray(t.y,dtype=float)],
                               [-v for t in fig.data if t.yaxis=='y2' for v in np.asarray(t.y,dtype=float)],level_band)
        if apart:
            (p0,p1),(l_top,l_bottom)=apart
            # равные деления: у обеих осей по TICKS интервалов, метки каждой оси — строго напротив друг друга
            l_top, l_bottom = min(-l_bottom, 0), max(-l_top, 0)
            fig.update_layout(yaxis={'autorange':False,'range':[p0,p1],'tick0':p0,'dtick':(p1-p0)/TICKS},
                              yaxis2={'autorange':False,'range':[l_top,l_bottom],'tick0':l_top,'dtick':(l_bottom-l_top)/TICKS})
    return fig


def response_title(wells,label=None,split='horizon'):
    return 'Горизонт '+str(label) if split=='horizon' else well_title(wells)

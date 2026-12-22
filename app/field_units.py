"""Explicit dimensions and exact scale conversions; no inferred missing units."""
import re, unicodedata
from functools import lru_cache

UNITS = {
 'mm':('length','mm',1.),'cm':('length','mm',10.),'m':('length','mm',1000.),
 'µm':('length','mm',.001),'μm':('length','mm',.001),'微米':('length','mm',.001),'米':('length','mm',1000.),
 'g/cm3':('density','g/cm³',1.),'g/cm³':('density','g/cm³',1.),'kg/m3':('density','g/cm³',.001),'kg/m³':('density','g/cm³',.001),
 'MPa':('pressure','MPa',1.),'Mpa':('pressure','MPa',1.),'kPa':('pressure','MPa',.001),'Pa':('pressure','MPa',.000001),
 'GPa':('pressure','MPa',1000.),'Gpa':('pressure','MPa',1000.),
 '%':('percent','%',1.),'‰':('permille','‰',1.),'℃':('temperature','℃',1.),'°C':('temperature','℃',1.),
 'mD':('permeability','mD',1.),'mL/min':('flow','mL/min',1.),'ml/min':('flow','mL/min',1.),
 'mg/L':('concentration','mg/L',1.),'条/cm':('fracture_density','条/cm',1.),'kN':('force','kN',1.),'KN':('force','kN',1.),
 'g':('mass','g',1.),'s':('time','s',1.),'ms':('time','s',.001),
 'mPa×s':('dynamic_viscosity','mPa·s',1.),'mPa·s':('dynamic_viscosity','mPa·s',1.),
 'cm3/g':('specific_volume','cm³/g',1.),'cm³·g−1':('specific_volume','cm³/g',1.),'cm3·g-1':('specific_volume','cm³/g',1.),
 'PV':('pore_volume','PV',1.),'mol%':('mole_fraction','mol%',1.),'%S':('mixed_layer','%S',1.),
 'μm3':('volume','µm³',1.),'µm3':('volume','µm³',1.),'cm3':('volume','µm³',1e12),
}

def unit_token(unit):
    value=unicodedata.normalize('NFKC',str(unit or '')).replace('μ','µ').replace('−','-').replace('⁻','-')
    return re.sub(r'\s+','',value).replace('g/cm^3','g/cm3').replace('kg/m^3','kg/m3')

@lru_cache(maxsize=2048)
def unit_info(unit):
    token=unit_token(unit)
    normalized={unit_token(key):val for key,val in UNITS.items()}
    return normalized.get(token, ('unknown:'+token, str(unit or ''), 1.))

@lru_cache(maxsize=4096)
def split_heading(raw, fallback=''):
    original=unicodedata.normalize('NFKC',str(raw or '')).strip(' \t\r\n:：')
    name=re.sub(r'\s+','',original).strip(':：')
    unit=fallback or ''
    match=re.search(r'\(([^()]*)\)$',name)
    if match and not unit_info(match[1])[0].startswith('unknown:'):
        unit=match[1];name=name[:match.start()]
    else:
        for candidate in sorted(UNITS,key=len,reverse=True):
            for sep in ('/',',','，'):
                suffix=sep+candidate
                if name.endswith(suffix):unit=candidate;name=name[:-len(suffix)];break
        if not unit:
            for candidate in sorted(UNITS,key=lambda s:len(unicodedata.normalize('NFKC',s)),reverse=True):
                token=unicodedata.normalize('NFKC',candidate)
                if name.endswith(token) and len(name)>len(token):
                    prefix=name[:-len(token)]
                    # Do not split a Latin word at a coincidental unit suffix
                    # (e.g. the last two letters in "Test Items"). Preserve
                    # explicit whitespace, including a line break in "Ka\nmD".
                    separate=bool(re.search(r'\s+'+re.escape(token)+r'$',original))
                    if not separate:
                        if re.search(r'[A-Za-z]$',prefix) and re.match(r'[A-Za-z]',token):continue
                        if len(token)==1 and token not in ('%','‰') and not re.search(r'[\u4e00-\u9fff]$',prefix):continue
                    unit=candidate;name=prefix;break
    return name.rstrip(':：'),unit

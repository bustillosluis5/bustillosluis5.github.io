"""Download only official BCB ODS tables and publish verified metadata."""
import argparse
from pathlib import Path
from urllib.request import Request, urlopen
from datetime import datetime, timezone, date, timedelta
from io import BytesIO
import calendar
import hashlib
import json
import re
import time
import zipfile
import xml.etree.ElementTree as ET

MAX_BYTES = 2_000_000
NS = '{urn:oasis:names:tc:opendocument:xmlns:table:1.0}'

def source_url(year):
    return f'https://www.bcb.gob.bo/librerias/indicadores/ufv/anualods.php?gestion={year}'

def verify(payload, year):
    if len(payload) > MAX_BYTES:
        raise ValueError('Tabla demasiado grande')
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        entry = archive.getinfo('content.xml')
        if entry.file_size > 5_000_000:
            raise ValueError('XML demasiado grande')
        xml = archive.read(entry)
    root = ET.fromstring(xml)
    if f'AÑO {year}' not in ''.join(root.itertext()):
        raise ValueError('La tabla no coincide con el año')
    header = False
    values = {}
    for row in root.iter(NS + 'table-row'):
        cells = []
        for cell in row:
            if cell.tag not in [NS+'table-cell', NS+'covered-table-cell']:
                continue
            repeat = min(13-len(cells), int(cell.get(NS+'number-columns-repeated','1')))
            cells += [''.join(cell.itertext()).strip()] * max(0, repeat)
        if len(cells) == 13 and cells[0] == 'DIAS' and cells[1] == 'ENERO' and cells[12] == 'DICIEMBRE':
            header = True
            continue
        if not header or len(cells) != 13 or not cells[0].isdigit():
            continue
        day = int(cells[0])
        for month in range(1,13):
            value = re.fullmatch(r'[↑↓→=]?\s*(\d+[,.]\d{5})',cells[month])
            if cells[month] and not value:
                raise ValueError('Celda con valor ambiguo o precisión inesperada')
            if value and 1 <= day <= calendar.monthrange(year,month)[1] and float(value[1].replace(',','.')) > 0:
                key = date(year,month,day).isoformat()
                if key in values:
                    raise ValueError('Fecha duplicada')
                values[key] = value[1].replace(',','.')
            elif value:
                raise ValueError('Valor en una fecha imposible')
    dates = list(values)
    if not dates:
        raise ValueError('No se encontraron valores diarios válidos')
    start = date(2001,12,7) if year == 2001 else date(year,1,1)
    end = date.fromisoformat(max(dates))
    expected = {(start + timedelta(days=i)).isoformat() for i in range((end-start).days+1)}
    if set(values) != expected:
        raise ValueError('La tabla tiene fechas faltantes o fuera de cobertura')
    return {'firstDate':min(dates),'lastDate':max(dates),'rows':len(dates),'values':values}

PUBLIC = 'https://bustillosluis5.github.io/buscador-ufvs/data/'

def fetch(url):
    with urlopen(Request(url, headers={'User-Agent':'AppsBustillos-UFV-Sync/2.0','Cache-Control':'no-cache'}),timeout=25) as response:
        if response.url != url:
            raise ValueError('La fuente redirigió la consulta')
        payload = response.read(MAX_BYTES + 1)
    if len(payload)>MAX_BYTES:
        raise ValueError('Respuesta demasiado grande')
    return payload

def verify_pair(payload, meta, year):
    coverage=verify(payload,year)
    if meta.get('year')!=year or meta.get('sourceUrl')!=source_url(year) or meta.get('sha256')!=hashlib.sha256(payload).hexdigest():
        raise ValueError('Procedencia o huella incorrecta')
    for key,value in coverage.items():
        if meta.get(key)!=value:
            raise ValueError(f'Respaldo distinto del ODS original: {key}')
    stamp=datetime.fromisoformat(meta['fetchedAt'])
    if stamp.tzinfo is None or stamp>datetime.now(timezone.utc)+timedelta(minutes=10):
        raise ValueError('Fecha de verificación incorrecta')
    return coverage

def changes(old,new):
    return {key:{'previous':value,'current':new.get(key)} for key,value in old.items() if new.get(key)!=value}

def sync_year(output, year):
    old_meta=output/f'{year}.json'
    old_ods=output/f'{year}.ods'
    saved=None
    if old_meta.exists() and old_ods.exists():
        saved=json.loads(old_meta.read_text())
        verify_pair(old_ods.read_bytes(),saved,year)
    payload=fetch(source_url(year))
    coverage=verify(payload,year)
    differences=changes(saved['values'],coverage['values']) if saved else {}
    if differences:
        # A second independent request must confirm changes to already published values.
        confirmed=verify(fetch(source_url(year)),year)
        if confirmed!=coverage:
            raise ValueError('El BCB no confirmó la corrección en la segunda descarga')
        if any(item['current'] is None for item in differences.values()):
            raise ValueError('La nueva tabla elimina fechas publicadas; requiere revisión')
    meta={'year':year,'sourceUrl':source_url(year),'fetchedAt':datetime.now(timezone.utc).isoformat(),
          'sha256':hashlib.sha256(payload).hexdigest(),**coverage,'verification':'exact-ods-values-v2'}
    verify_pair(payload,meta,year)
    output.mkdir(parents=True,exist_ok=True)
    if differences:
        audit=output/f'{year}-revisions.json'
        history=json.loads(audit.read_text()) if audit.exists() else []
        history.append({'confirmedAt':meta['fetchedAt'],'previousSha256':saved['sha256'],
                        'sourceSha256':meta['sha256'],'changes':differences})
        audit.write_text(json.dumps(history,ensure_ascii=False,indent=2)+'\n')
    old_ods.write_bytes(payload)
    old_meta.write_text(json.dumps(meta,ensure_ascii=False,indent=2)+'\n')
    # Re-read the exact files that will be published, not only in-memory objects.
    verify_pair(old_ods.read_bytes(),json.loads(old_meta.read_text()),year)
    print(f'{year}: {coverage["rows"]} valores exactos, hasta {coverage["lastDate"]}; correcciones {len(differences)}',flush=True)
    return meta

def audit_directory(output):
    tables=[]
    for path in sorted(output.glob('*.ods')):
        year=int(path.stem)
        meta=json.loads(path.with_suffix('.json').read_text())
        verify_pair(path.read_bytes(),meta,year)
        tables.append(meta)
    if not tables:
        raise ValueError('No hay tablas verificadas')
    return tables

def verify_public(output):
    # Compare published bytes and every JSON date/value to the artifact just deployed.
    for meta in audit_directory(output):
        year=meta['year']
        actual=json.loads(fetch(PUBLIC+f'{year}.json'))
        payload=fetch(PUBLIC+f'{year}.ods')
        verify_pair(payload,actual,year)
        if actual!=meta:
            raise ValueError(f'La publicación de {year} no coincide con el artefacto')
    print('Publicación comprobada: ODS, huellas, fechas y valores coinciden.',flush=True)

def restore_public(output):
    # Preserve the last deployed baseline and correction history between scheduled runs.
    output.mkdir(parents=True,exist_ok=True)
    status=json.loads(fetch(PUBLIC+'status.json'))
    years=status['years']
    if not isinstance(years,list) or not years or any(type(y) is not int or not 2001<=y<=datetime.now(timezone.utc).year+1 for y in years):
        raise ValueError('Listado de años publicado inválido')
    for year in sorted(set(years)):
        path=output/f'{year}.ods'
        meta=json.loads(fetch(PUBLIC+f'{year}.json'))
        payload=fetch(PUBLIC+f'{year}.ods')
        verify_pair(payload,meta,year)
        path.write_bytes(payload)
        path.with_suffix('.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2)+'\n')
        try:
            history=fetch(PUBLIC+f'{year}-revisions.json')
        except Exception as error:
            if getattr(error,'code',None)!=404:
                raise
        else:
            if not isinstance(json.loads(history),list):
                raise ValueError('Historial inválido')
            (output/f'{year}-revisions.json').write_bytes(history)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--bootstrap',action='store_true')
    parser.add_argument('--allow-stored',action='store_true')
    parser.add_argument('--verify-public',action='store_true')
    parser.add_argument('--restore-public',action='store_true')
    args=parser.parse_args()
    if args.verify_public:
        verify_public(args.output)
        return
    if args.restore_public:
        restore_public(args.output)
    if list(args.output.glob("*.ods")):
        audit_directory(args.output)
    current=datetime.now(timezone.utc).year
    years=range(2001,current+1)
    sync_warning=False
    for year in years:
        old=args.output/f'{year}.ods'
        old_meta=args.output/f'{year}.json'
        try:
            sync_year(args.output,year)
        except Exception:
            time.sleep(2)
            try:
                sync_year(args.output,year)
            except Exception:
                if not args.allow_stored or not old.exists() or not old_meta.exists():
                    raise
                saved=json.loads(old_meta.read_text())
                verify_pair(old.read_bytes(),saved,year)
                age=datetime.now(timezone.utc)-datetime.fromisoformat(saved['fetchedAt'])
                if saved['sha256']!=hashlib.sha256(old.read_bytes()).hexdigest() or (year==current and age.total_seconds()>48*3600):
                    raise
                sync_warning=True
                print(f'::warning::No se pudo actualizar {year}; se conserva la tabla verificada con su fecha original.',flush=True)
    if datetime.now(timezone.utc).month == 12:
        try:
            sync_year(args.output,current+1)
        except Exception as error:
            # The next year's table may not have been published. Keep prior valid data.
            print(f'{current+1}: todavía no disponible ({type(error).__name__})',flush=True)
    metadata=audit_directory(args.output)
    current_meta=next(item for item in metadata if item['year']==current)
    status={'checkedAt':current_meta['fetchedAt'],'lastPublishedDate':max(item['lastDate'] for item in metadata),
            'years':sorted(item['year'] for item in metadata),'sourceUrl':'https://www.bcb.gob.bo/?q=servicios/ufv/datos_estadisticos',
            'scheduledInterval':'hourly','syncWarning':sync_warning}
    (args.output/'status.json').write_text(json.dumps(status,ensure_ascii=False,indent=2)+'\n')

if __name__=='__main__':
    main()

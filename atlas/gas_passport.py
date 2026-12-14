"""Локальное чтение паспорта качества газа по СТО Газпром 089-2010."""
from io import BytesIO
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import unquote
from zipfile import ZipFile, BadZipFile

from .contract import ParamError
from .research_reports import ocr_file

LIMIT = 25 * 1024 * 1024
COMPONENTS = ('Метан', 'Этан', 'Пропан', 'Изобутан', 'н-Бутан', 'Изопентан',
              'н-Пентан', 'Неопентан', 'C6+', 'Гелий', 'Водород', 'Азот', 'Кислород', 'CO₂')


def parse(text):
    # В таблице последняя графа — результат, до неё идут нормативы и номера ГОСТ.
    text = text.replace(',', '.').replace('\xa0', ' ')
    text = re.sub(r'(?<=\d)\s*\.\s*(?=\d)', '.', text)
    text = re.sub(r'\\circ', '°', text).replace('℃', '°C')
    text = re.sub(r'\\(?:mathrm|text)|[$^{}]', '', text)
    if not re.search(r'101\.325\b', text) or not re.search(r'\b20(?:\.0)?\s*°?\s*[СC]', text):
        raise ParamError('Не подтверждены стандартные условия 20 °C и 101,325 кПа. Сверьте паспорт.')
    rows = []
    for line in text.splitlines():
        numbers = re.findall(r'(?<![\d.])(\d{1,2}\.\d{1,6})(?![\d.])', line)
        if numbers:
            # MinerU иногда объединяет 12 компонентов (метан–азот) в одну строку.
            if len(numbers) >= 12 and re.search('метан', line, re.I):
                rows.extend((line, float(v)) for v in numbers[-12:])
            else:
                rows.append((line, float(numbers[-1])))
    density = [v for i, (_, v) in enumerate(rows) if .4 <= v <= 2 and
               re.search(r'плотност|31369', ' '.join(s for s, _ in rows[max(0, i-1):i+1]), re.I)]
    if len(density) != 1:
        # OCR может вывести все результаты одной ячейкой или разделить название и значение.
        section = re.split(r'плотност|31369', text, flags=re.I)[-1].split('101.325')[0]
        density = [float(v) for v in re.findall(r'(?<![\d.])([01]\.\d{3,5})(?!\d)', section)
                   if .4 <= float(v) <= 2] if section != text.split('101.325')[0] else []
    if len(density) != 1:
        raise ParamError('Не удалось однозначно определить плотность газа в строке 10 паспорта.')
    # Не подставляем пропущенные компоненты или нормативы вместо результатов.
    composition = {}
    for i, (_, value) in enumerate(rows):
        if 50 < value < 100 and re.search('[мm][еe][тtr][аa][нnh]', rows[i][0], re.I):
            values = [v for _, v in rows[i:i+len(COMPONENTS)]]
            if len(values) == len(COMPONENTS) and abs(sum(values)-100) <= .1:
                composition = dict(zip(COMPONENTS, values))
                break
    return dict(density=density[0], gravity=round(density[0] / 1.2041, 6), composition=composition)


def inspect(body, password=''):
    if not body or len(body) > LIMIT:
        raise ParamError('Выберите PDF или ZIP до 25 МБ.')
    if body.startswith(b'PK'):
        try:
            with ZipFile(BytesIO(body)) as archive:
                files = [f for f in archive.infolist() if f.filename.lower().endswith('.pdf')]
                if len(files) != 1 or files[0].file_size > LIMIT:
                    raise ParamError('Нужен один PDF до 25 МБ в архиве.')
                body = archive.read(files[0], pwd=unquote(password).encode())
        except (RuntimeError, BadZipFile, ValueError, OSError) as exc:
            raise ParamError('Не удалось открыть ZIP. Проверьте пароль или выберите распакованный PDF.') from exc
    if not body.startswith(b'%PDF'):
        raise ParamError('Ожидается паспорт в PDF.')
    with TemporaryDirectory() as temp:
        path = Path(temp) / 'passport.pdf'
        path.write_bytes(body)
        if shutil.which('pdftoppm') and shutil.which('tesseract'):
            try:
                subprocess.run(['pdftoppm', '-l', '2', '-scale-to', '2400', '-png', str(path),
                                str(path.parent / 'page')], check=True, timeout=30, capture_output=True)
                pages = [subprocess.run(['tesseract', str(p), 'stdout', '--psm', '6'], check=True,
                         timeout=45, capture_output=True).stdout.decode('utf8') for p in sorted(path.parent.glob('page*.png'))]
                return dict(parse('\n'.join(pages)), source='Tesseract')
            except (subprocess.SubprocessError, OSError, ParamError):
                pass
        result = ocr_file(path, True)
        try:
            from pxg_core.ocr_mineru import read_ocr_pages
            pages = read_ocr_pages(str(result))
        except (ImportError, ValueError, OSError) as exc:
            raise ParamError('Для таблиц MinerU требуется комплект «База ПХГ» и корректный результат OCR.') from exc
        return dict(parse('\n'.join(line for page in pages for line in page)), source='MinerU')

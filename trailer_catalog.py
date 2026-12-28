"""Curated vehicle/trailer artwork: only offer complete rendered combinations."""
from pathlib import Path
import re

ART = Path(__file__).resolve().parent / 'assets' / 'tachograph' / 'legacy'
LABELS = {
    'box': 'Dry Box',
    'curtain': 'Curtainsider',
    'reefer': 'Refrigerated Trailer',
    'flatbed': 'Flatbed',
    'tanker': 'Tanker',
    'container': 'Container Carrier',
    'low-loader-nacelle': 'Wind Turbine Nacelle',
    'low-loader-blade': 'Oversized Wind Turbine Blade',
    'low-loader-transformer': 'Heavy Transformer',
    'low-loader-excavator': 'Excavator',
    'low-loader-locomotive': 'Locomotive',
    'low-loader-boiler': 'Industrial Boiler',
}
RECOVERY = {'scania-s-wrecker', 'daf-wrecker', 'mercedes-actros-wrecker'}
DEFAULT_LABELS = {
    'volvo-fh6': LABELS['box'],
    'scania-s-r-next-gen': LABELS['box'],
    **{k: 'Dry Van' for k in ('freightliner-cascadia','kenworth-t680','kenworth-w900-highway-killer','peterbilt-389','volvo-vnl-2025','western-star-57x')},
    'volvo-fh16-heavy-haul': LABELS['low-loader-nacelle'],
    'scania-s-8x4-heavy-haul': LABELS['low-loader-blade'],
    'man-tgx-8x4-heavy-haul': LABELS['low-loader-transformer'],
    'mercedes-actros-8x4-heavy-haul': LABELS['low-loader-locomotive'],
    'daf-xf-8x4-heavy-haul': LABELS['low-loader-excavator'],
}
HEAVY = {'volvo-fh16-heavy-haul', 'scania-s-8x4-heavy-haul', 'man-tgx-8x4-heavy-haul', 'mercedes-actros-8x4-heavy-haul', 'daf-xf-8x4-heavy-haul'}

def _known_truck(truck):
    return isinstance(truck, str) and bool(re.fullmatch('[a-z0-9-]+', truck)) and (ART/'scenes'/f'{truck}.webp').is_file()

def available(truck):
    if not _known_truck(truck):
        return {}
    if truck in RECOVERY:
        return {'auto': 'Fixed Underlift Recovery'}
    options={'auto': 'Default — '+DEFAULT_LABELS[truck] if truck in DEFAULT_LABELS else 'Fleet Default'}
    for key,label in LABELS.items():
        if (key.startswith('low-loader-')) != (truck in HEAVY):
            continue
        if (ART/'trailer-scenes'/f'{truck}--{key}.webp').is_file():
            options[key]=label
    return options

def chosen(truck, trailer):
    return trailer if isinstance(trailer,str) and trailer in available(truck) else 'auto'

def label(truck,trailer):
    return available(truck).get(chosen(truck,trailer),'Fleet Default').removeprefix('Default — ')

def resolve(truck, value):
    if not isinstance(value,str):return ''
    normalized=value.casefold().strip()
    if normalized in ('default','automatic','auto'):return 'auto' if available(truck) else ''
    return next((k for k,v in available(truck).items() if normalized in (k,v.casefold(),v.removeprefix('Default — ').casefold())),'')

def scene_path(truck,trailer):
    if not _known_truck(truck):
        raise ValueError('Unknown fleet artwork')
    key=chosen(truck,trailer)
    return ART/'scenes'/f'{truck}.webp' if key=='auto' else ART/'trailer-scenes'/f'{truck}--{key}.webp'

def caption(truck,trailer,name):
    description=label(truck,trailer)
    return name if description=='Fleet Default' else f'{name} · {description.upper()}'

def matrix(trucks):
    return {truck:available(truck) for truck in trucks}


EDITIONS = frozenset(('combined','trucksbook','trucky','haulmp'))

def edition_scene_path(truck,trailer,edition):
    """Resolve exact compatible rig AND edition, never another rig."""
    if not isinstance(edition,str) or edition not in EDITIONS:
        raise ValueError('Unknown card edition')
    base=scene_path(truck,trailer)
    path=ART/'edition-scenes'/edition/base.name
    # Missing assets fail closed to the already-approved exact rig image,
    # never a mismatched rig or misleading alternative. Release checks
    # separately require the full distinct matrix before publishing.
    return path if path.is_file() else base

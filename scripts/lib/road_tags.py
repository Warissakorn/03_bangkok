"""OSM road tags shared by network preparation and graph loading."""

import math
import re


_HSTORE_PAIR = re.compile(r'"((?:[^"\\]|\\.)*)"\s*=>\s*"((?:[^"\\]|\\.)*)"')
_SPEED = re.compile(r'(\d+(?:\.\d+)?)\s*(km/h|kmh|kph|mph)?', re.IGNORECASE)
_RESTRICTED_ACCESS = {'no', 'private', 'agricultural', 'forestry', 'military', 'emergency', 'permit'}
_ROAD_FIELDS = ('highway', 'junction', 'oneway', 'oneway:motor_vehicle', 'oneway:motorcar',
                'oneway_i', 'motorcar', 'motor_vehicle', 'vehicle', 'access',
                'lanes', 'lanes:forward', 'lanes:backward', 'lanes:both_ways',
                'layer', 'bridge', 'tunnel')


def _text(value):
    s = '' if value is None else str(value).strip().lower()
    return '' if s == 'null' else s


def read_road_tags(feature):
    """Get road tags from a QGIS feature, including GDAL's legacy other_tags."""
    fields = feature.fields()
    extra_index = fields.indexOf('other_tags')
    extra = feature[extra_index] if extra_index >= 0 else None
    tags = dict(_HSTORE_PAIR.findall(str(extra))) if extra else {}
    for name in _ROAD_FIELDS:
        # By default GDAL replaces ':' with '_' in promoted tag names.
        index = fields.indexOf(name)
        if index < 0 and ':' in name:
            index = fields.indexOf(name.replace(':', '_'))
        if index >= 0:
            value = feature[index]
            if _text(value):
                tags[name] = value
    return tags


def road_direction(tags):
    """Return -1 for reverse, 0 for two-way and 1 for forward OSM geometry."""
    for name in ('oneway:motorcar', 'oneway:motor_vehicle', 'oneway'):
        value = _text(tags.get(name))
        if value in ('yes', 'true', '1'):
            return 1
        if value in ('-1', 'reverse'):
            return -1
        if value in ('no', 'false', '0', 'alternating', 'reversible'):
            return 0
    if _text(tags.get('junction')) == 'roundabout' or _text(tags.get('highway')) == 'motorway':
        return 1
    recorded = _text(tags.get('oneway_i'))
    return int(recorded) if recorded in ('-1', '0', '1') else 0


def is_public_motor_road(tags):
    """Exclude ways without general motor access; keep local destinations."""
    for name in ('motorcar', 'motor_vehicle', 'vehicle', 'access'):
        value = _text(tags.get(name))
        if value:
            return value not in _RESTRICTED_ACCESS
    return True


def _positive_integer(value):
    text = _text(value)
    if re.fullmatch(r'\d+(?:\.0+)?', text):
        number = int(text.split('.')[0])
        if number > 0:
            return number
    return None


def directional_lanes(tags, direction, default_lanes=2):
    """Number of lanes by OSM geometry direction.

    A bidirectional single lane is shared. The two directional lane counts
    describe usable lanes and need not sum to the physical lane count.
    """
    total = _positive_integer(tags.get('lanes'))
    forward = _positive_integer(tags.get('lanes:forward'))
    backward = _positive_integer(tags.get('lanes:backward'))
    shared_turn = _positive_integer(tags.get('lanes:both_ways')) or 0
    if direction > 0:
        return forward or total or default_lanes, 0
    if direction < 0:
        return 0, backward or total or default_lanes

    available = max((total or default_lanes) - shared_turn, 1)
    if forward and backward:
        return forward, backward
    if forward:
        return forward, max(available - forward, 1)
    if backward:
        return max(available - backward, 1), backward
    return max(available // 2, 1), max(available // 2, 1)


def road_grade(tags):
    """Decode the explicit layer, with bridge/tunnel defaults when absent."""
    layer = _text(tags.get('layer'))
    if re.fullmatch(r'[+-]?\d+', layer):
        return int(layer)
    bridge = _text(tags.get('bridge'))
    tunnel = _text(tags.get('tunnel'))
    if bridge and bridge not in ('no', 'false', '0'):
        return 1
    if tunnel and tunnel not in ('no', 'false', '0'):
        return -1
    return 0


def speed_kmh(value, default):
    """Parse numeric OSM speed and explicit units, using the class default otherwise."""
    match = _SPEED.fullmatch(_text(value))
    if not match:
        return default
    speed = float(match[1])
    if not math.isfinite(speed) or speed <= 0:
        return default
    return speed * 1.609344 if match[2] == 'mph' else speed

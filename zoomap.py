"""The zoo map: pin and walkway data in metres from the zoo centre (x = east, y = north).
Edit the numbers below to match your real layout. Enclosure pins use the enclosure ids from
the database; a pin for an enclosure that is archived is simply not shown."""
import math

import config

# kind: gate / enclosure / restroom / food / aid / junction (junctions are invisible walkway corners)
NODES = [
    {"id": "gate",    "kind": "gate",      "name": "Main gate",       "x": 0,    "y": -205},
    {"id": "plaza",   "kind": "junction",  "name": "Plaza",           "x": 0,    "y": -160},
    {"id": "restroom","kind": "restroom",  "name": "Restrooms",       "x": -110, "y": -150},
    {"id": "cafe",    "kind": "food",      "name": "Cafe",            "x": 115,  "y": -150},
    {"id": "aid",     "kind": "aid",       "name": "First aid",       "x": 0,    "y": -100},
    {"id": "hub",     "kind": "junction",  "name": "Hub",             "x": 0,    "y": -45},
    {"id": "mid",     "kind": "junction",  "name": "Middle path",     "x": 0,    "y": 30},
    {"id": "north",   "kind": "junction",  "name": "North path",      "x": 0,    "y": 150},
    {"id": "reptile", "kind": "enclosure", "name": "Reptile House",   "x": -115, "y": 30},
    {"id": "penguin", "kind": "enclosure", "name": "Penguin Pool",    "x": 115,  "y": 30},
    {"id": "frog",    "kind": "enclosure", "name": "Rainforest House","x": -115, "y": 150},
    {"id": "owl",     "kind": "enclosure", "name": "Nocturnal House", "x": 115,  "y": 150},
]
EDGES = [("gate", "plaza"), ("plaza", "restroom"), ("plaza", "cafe"), ("plaza", "aid"), ("aid", "hub"),
         ("hub", "mid"), ("mid", "reptile"), ("mid", "penguin"), ("mid", "north"),
         ("north", "frog"), ("north", "owl")]

M_PER_DEG_LAT = 111_320.0


def to_metres(lat, lng):
    """GPS point -> (x east, y north) metres from the zoo centre."""
    x = (lng - config.ZOO_LNG) * M_PER_DEG_LAT * math.cos(math.radians(config.ZOO_LAT))
    y = (lat - config.ZOO_LAT) * M_PER_DEG_LAT
    return x, y


def distance_from_centre(lat, lng):
    x, y = to_metres(lat, lng)
    return math.hypot(x, y)


def inside(lat, lng):
    return distance_from_centre(lat, lng) <= config.ZOO_RADIUS_M


def nearest_place(lat, lng, nodes=None):
    """Name of the closest named pin to a GPS point, or None if the point is missing."""
    if lat is None or lng is None:
        return None
    x, y = to_metres(lat, lng)
    best = min((n for n in (nodes or NODES) if n["kind"] != "junction"),
               key=lambda n: math.hypot(n["x"] - x, n["y"] - y))
    return best["name"]

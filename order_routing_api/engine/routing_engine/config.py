"""Business constants from ASSIGNMENT.md, in one place so a rule change is a one-line edit."""

# Depot coordinates (docs/DATA_DICTIONARY.md).
DEPOTS: dict[str, tuple[float, float]] = {
    "DEL": (28.6139, 77.2090),
    "BOM": (19.0760, 72.8777),
    "BLR": (12.9716, 77.5946),
    "HYD": (17.3850, 78.4867),
}

EARTH_RADIUS_KM = 6371.0
AVERAGE_SPEED_KMH = 40.0
HANDLING_HOURS = 0.5
MAX_DRIVING_HOURS = 9.0
MAX_PICKUP_DISTANCE_KM = 100.0
HMV_REQUIRED_ABOVE_GVW_KG = 7500.0  # strictly above: a 7,400 kg reefer is fine with LMV

LICENCE_CLASSES = ("LMV", "HMV")
TRUCK_STATUSES = ("available", "maintenance")
TRUCK_TYPES = ("mini", "lcv", "14ft", "20ft", "reefer", "reefer_hv")
PRIORITIES = ("express", "standard")

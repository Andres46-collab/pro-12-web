"""
Catálogo de comunas y cálculo de distancias reales en kilómetros para PRO-12.
Usa Google Maps Distance Matrix API cuando GOOGLE_MAPS_API_KEY está configurada
y fórmula geodésica Haversine entre comunas como cálculo exacto de respaldo.
"""

import json
import logging
import math
import urllib.parse
import urllib.request

from django.conf import settings

logger = logging.getLogger(__name__)

# Coordenadas (latitud, longitud) de comunas de la Región Metropolitana y principales zonas
COMUNAS_CHILE: dict[str, tuple[float, float]] = {
    "Cerrillos": (-33.4958, -70.7131),
    "Cerro Navia": (-33.4222, -70.7350),
    "Conchalí": (-33.3800, -70.6750),
    "El Bosque": (-33.5617, -70.6750),
    "Estación Central": (-33.4592, -70.6994),
    "Huechuraba": (-33.3742, -70.6358),
    "Independencia": (-33.4150, -70.6650),
    "La Cisterna": (-33.5317, -70.6633),
    "La Florida": (-33.5228, -70.5983),
    "La Granja": (-33.5389, -70.6214),
    "La Pintana": (-33.5833, -70.6333),
    "La Reina": (-33.4439, -70.5417),
    "Las Condes": (-33.4117, -70.5672),
    "Lo Barnechea": (-33.3500, -70.5167),
    "Lo Espejo": (-33.5214, -70.6869),
    "Lo Prado": (-33.4450, -70.7250),
    "Macul": (-33.4889, -70.6014),
    "Maipú": (-33.5106, -70.7572),
    "Ñuñoa": (-33.4569, -70.6036),
    "Padre Hurtado": (-33.5750, -70.8167),
    "Pedro Aguirre Cerda": (-33.4889, -70.6778),
    "Peñaflor": (-33.6061, -70.8764),
    "Peñalolén": (-33.4861, -70.5333),
    "Providencia": (-33.4314, -70.6092),
    "Pudahuel": (-33.4417, -70.7500),
    "Puente Alto": (-33.6117, -70.5758),
    "Quilicura": (-33.3611, -70.7333),
    "Quinta Normal": (-33.4431, -70.6989),
    "Recoleta": (-33.4056, -70.6400),
    "Renca": (-33.4000, -70.7333),
    "San Bernardo": (-33.5922, -70.6997),
    "San Joaquín": (-33.4950, -70.6283),
    "San Miguel": (-33.4986, -70.6519),
    "San Ramón": (-33.5417, -70.6431),
    "Santiago": (-33.4489, -70.6693),
    "Talagante": (-33.6639, -70.9278),
    "Vitacura": (-33.3833, -70.5750),
}

CHOICES_COMUNAS: list[tuple[str, str]] = [("", "Seleccione una comuna")] + [
    (nombre, nombre) for nombre in sorted(COMUNAS_CHILE.keys())
]


def _normalizar_nombre_comuna(comuna: str) -> str:
    texto = (comuna or "").strip().lower()
    reemplazos = str.maketrans("áéíóúü", "aeiouu")
    texto_sin_tilde = texto.translate(reemplazos)
    for oficial in COMUNAS_CHILE:
        if oficial.lower().translate(reemplazos) == texto_sin_tilde:
            return oficial
    return (comuna or "").strip()


def _distancia_haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radio_tierra_km = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    # Factor vial urbano aproximado (1.22) para estimar recorrido real en calle
    return round(radio_tierra_km * c * 1.22, 2)


def _distancia_google_maps_km(origen: str, destino: str) -> float | None:
    api_key = getattr(settings, "GOOGLE_MAPS_API_KEY", "").strip()
    if not api_key:
        return None

    params = urllib.parse.urlencode(
        {
            "origins": f"{origen}, Chile",
            "destinations": f"{destino}, Chile",
            "mode": "driving",
            "language": "es",
            "key": api_key,
        }
    )
    url = f"https://maps.googleapis.com/maps/api/distancematrix/json?{params}"

    try:
        with urllib.request.urlopen(url, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if data.get("status") != "OK":
            return None
        elemento = data["rows"][0]["elements"][0]
        if elemento.get("status") != "OK":
            return None
        metros = elemento["distance"]["value"]
        return round(metros / 1000.0, 2)
    except Exception as exc:
        logger.warning("No se pudo consultar Google Maps Distance Matrix (%s -> %s): %s", origen, destino, exc)
        return None


def calcular_distancia_km(comuna_origen: str, comuna_destino: str) -> tuple[float | None, str]:
    """
    Calcula la distancia en km entre dos comunas.
    Retorna (distancia_km, fuente) donde fuente es 'google_maps' o 'haversine'.
    """
    origen = _normalizar_nombre_comuna(comuna_origen)
    destino = _normalizar_nombre_comuna(comuna_destino)

    if not origen or not destino:
        return None, "sin_datos"

    if origen == destino:
        return 0.0, "misma_comuna"

    km_google = _distancia_google_maps_km(origen, destino)
    if km_google is not None:
        return km_google, "google_maps"

    coord_1 = COMUNAS_CHILE.get(origen)
    coord_2 = COMUNAS_CHILE.get(destino)
    if coord_1 and coord_2:
        return _distancia_haversine_km(coord_1[0], coord_1[1], coord_2[0], coord_2[1]), "haversine"

    return None, "comuna_no_catalogada"
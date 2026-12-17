"""Request and response serializers for the fuel route API."""

from rest_framework import serializers


class LocationField(serializers.Field):
    """An address string, or an object with lat and lon."""

    def to_internal_value(self, data):
        if isinstance(data, str):
            query = " ".join(data.split())
            if not query:
                raise serializers.ValidationError("Provide an address or a lat/lon object.")
            return {"kind": "address", "query": query}
        if isinstance(data, dict):
            missing = [name for name in ("lat", "lon") if name not in data]
            if missing or set(data) - {"lat", "lon"}:
                raise serializers.ValidationError("A coordinate location needs lat and lon only.")
            try:
                latitude = float(data["lat"])
                longitude = float(data["lon"])
            except (TypeError, ValueError):
                raise serializers.ValidationError("lat and lon must be numbers.")
            if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
                raise serializers.ValidationError("lat or lon is out of range.")
            return {"kind": "coordinates", "lat": latitude, "lon": longitude}
        raise serializers.ValidationError("Provide an address or a lat/lon object.")

    def to_representation(self, value):
        return value


class RouteRequestSerializer(serializers.Serializer):
    start = LocationField()
    finish = LocationField()

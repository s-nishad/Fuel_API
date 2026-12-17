"""Request and response serializers for the fuel route API."""

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers


@extend_schema_field(
    {
        "oneOf": [
            {"type": "string", "minLength": 1, "example": "Chicago, IL"},
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["lat", "lon"],
                "properties": {
                    "lat": {"type": "number", "minimum": -90, "maximum": 90},
                    "lon": {"type": "number", "minimum": -180, "maximum": 180},
                },
            },
        ]
    }
)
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
            if isinstance(data["lat"], bool) or isinstance(data["lon"], bool):
                raise serializers.ValidationError("lat and lon must be numbers.")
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


class ResolvedLocationSerializer(serializers.Serializer):
    lat = serializers.FloatField()
    lon = serializers.FloatField()
    label = serializers.CharField()


class FuelStopSerializer(serializers.Serializer):
    name = serializers.CharField()
    address = serializers.CharField()
    city = serializers.CharField()
    state = serializers.CharField()
    lat = serializers.CharField()
    lon = serializers.CharField()
    price_per_gallon = serializers.CharField()
    gallons_purchased = serializers.CharField()
    cost = serializers.CharField()
    route_mile = serializers.CharField()


class RouteResponseSerializer(serializers.Serializer):
    start = ResolvedLocationSerializer()
    finish = ResolvedLocationSerializer()
    distance_miles = serializers.FloatField()
    duration_seconds = serializers.IntegerField()
    fuel_consumed_gallons = serializers.CharField()
    fuel_purchased_gallons = serializers.CharField()
    fuel_purchase_cost = serializers.CharField()
    stops = FuelStopSerializer(many=True)
    route = serializers.JSONField()
    map = serializers.JSONField()


class ApiErrorSerializer(serializers.Serializer):
    detail = serializers.CharField()
    fields = serializers.DictField(
        child=serializers.ListField(child=serializers.CharField()),
        required=False,
    )

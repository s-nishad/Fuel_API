from django.http import JsonResponse
from drf_spectacular.utils import OpenApiExample, extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.serializers import ApiErrorSerializer, RouteRequestSerializer, RouteResponseSerializer
from apps.core.services.planner import PlanFailure, attach_fuel_plan
from apps.core.services.routing import RouteFailure, build_route
from apps.core.services.stations import load_planning_stations


def root(request):
    return JsonResponse({
        "service": "fuel-api",
        "status": "ok",
    })


class RouteView(APIView):
    """Driving route between two US locations, plus the fuel stops for that route."""

    @extend_schema(
        operation_id="createRoute",
        summary="Plan a driving route and its fuel stops",
        description=(
            "Geocode any text locations, request one driving route, and choose "
            "fuel stops along that route. An uncached address pair uses two "
            "Nominatim calls and one OSRM call. Coordinates skip geocoding. "
            "Nominatim calls are at least one second apart."
        ),
        request=RouteRequestSerializer,
        responses={
            200: RouteResponseSerializer,
            400: ApiErrorSerializer,
            502: ApiErrorSerializer,
        },
        examples=[
            OpenApiExample(
                "Addresses",
                request_only=True,
                value={"start": "Chicago, IL", "finish": "Denver, CO"},
            ),
            OpenApiExample(
                "Coordinates",
                request_only=True,
                value={
                    "start": {"lat": 41.8781, "lon": -87.6298},
                    "finish": {"lat": 39.7392, "lon": -104.9903},
                },
            ),
        ],
    )
    def post(self, request):
        serializer = RouteRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            payload = build_route(
                serializer.validated_data["start"],
                serializer.validated_data["finish"],
            )
            attach_fuel_plan(payload, load_planning_stations())
        except RouteFailure as exc:
            return Response({"detail": exc.detail}, status=exc.status_code)
        except PlanFailure as exc:
            return Response({"detail": exc.detail}, status=400)
        return Response(payload)

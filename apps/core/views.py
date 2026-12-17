from django.http import JsonResponse
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.serializers import RouteRequestSerializer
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

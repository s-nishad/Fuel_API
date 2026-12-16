from django.http import JsonResponse


def root(request):
    return JsonResponse({
        "service": "fuel-api",
        "status": "ok",
    })

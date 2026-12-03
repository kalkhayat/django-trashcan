"""Records the signed-in user as the one deleting, for the whole request."""

from asgiref.sync import iscoroutinefunction, markcoroutinefunction

from trashcan.context import actor


class TrashcanMiddleware:
    """Put it after AuthenticationMiddleware."""

    sync_capable = True
    async_capable = True

    def __init__(self, get_response):
        self.get_response = get_response
        self.is_async = iscoroutinefunction(get_response)
        if self.is_async:
            markcoroutinefunction(self)

    def __call__(self, request):
        if self.is_async:
            return self.__acall__(request)
        with actor(lambda: getattr(request, "user", None)):
            return self.get_response(request)

    async def __acall__(self, request):
        with actor(lambda: getattr(request, "user", None)):
            return await self.get_response(request)

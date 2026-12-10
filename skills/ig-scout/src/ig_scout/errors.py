class ScoutError(Exception):
    pass


class LoginRequired(ScoutError):
    pass


class RateLimited(ScoutError):
    pass


class Blocked(ScoutError):
    pass


class NotAvailable(ScoutError):
    pass


class ProxyRequired(ScoutError):
    pass

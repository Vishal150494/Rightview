class SettingsError(ValueError):
    pass


def load_rules(settings, users):
    raise NotImplementedError


def may_read(username, file):
    raise NotImplementedError


def may_add(username, folder):
    raise NotImplementedError


def may_move(username, source, destination):
    raise NotImplementedError

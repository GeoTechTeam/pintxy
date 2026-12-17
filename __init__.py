def classFactory(iface):
    from .add_point_plugin import AddPointPlugin
    return AddPointPlugin(iface)
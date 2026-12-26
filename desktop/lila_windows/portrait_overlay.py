"""Original portrait hosted by the existing native avatar window."""
from .live2d_overlay import Live2DOverlay, host_path
from .portrait_scene import PortraitSceneServer


class PortraitOverlay(Live2DOverlay):
    def __init__(self, host, on_error):
        self.host, self.on_error = host, on_error
        self.scene = PortraitSceneServer()
        self.process = None

    @classmethod
    def create(cls, on_error):
        host = host_path()
        if not host.is_file():
            raise ValueError("Сначала собери нативный хост аватара.")
        return cls(host, on_error)

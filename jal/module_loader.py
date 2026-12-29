import importlib
import logging
import pkgutil
from typing import Iterator
from PySide6.QtWidgets import QApplication


# Yields (module, class) for every module of the package that names the class it provides in its attribute 'marker'.
# A module without the marker holds shared code. One that can't be used is reported and skipped, the others still load.
def provided_classes(package: str, marker: str) -> Iterator[tuple]:
    for info in pkgutil.iter_modules(importlib.import_module(package).__path__):
        name = f"{package}.{info.name}"
        try:
            module = importlib.import_module(name)
        except ImportError as e:
            logging.error(QApplication.translate("ModuleLoader", "Module can't be imported: ") + f"{name} ({e})")
            continue
        class_name = getattr(module, marker, None)
        if class_name is None:
            continue
        provided = getattr(module, class_name, None)
        if provided is None:
            logging.error(QApplication.translate("ModuleLoader", "Module has no class that it names: ")
                          + f"{name}.{class_name}")
            continue
        logging.debug(f"Class '{class_name}' was loaded from '{name}'")
        yield module, provided

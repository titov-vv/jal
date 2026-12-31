import importlib
import sys
from dataclasses import dataclass
from importlib.util import find_spec
from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP
from jal.db.settings_registry import SettingDescriptor, SettingsRegistry, SettingType


# A package that JAL works without, but some of its functions don't. The module that uses it registers it.
@dataclass
class OptionalPackage:
    name: str             # as pip knows it
    purpose: str          # what doesn't work without it, wrapped in QT_TRANSLATE_NOOP("Preferences", ...)
    module: str           # what is imported of it
    library: str = ''     # a system library that the package needs and doesn't bring along

    INSTALLED = 'installed'
    MISSING = 'missing'
    NO_LIBRARY = 'no_library'

    # A package is imported only if its library is to be checked, as the import of a big one takes seconds
    def state(self) -> str:
        if find_spec(self.module.split('.')[0]) is None:
            return self.MISSING
        if self.library:
            try:
                importlib.import_module(self.module)
            except (ImportError, OSError):
                return self.NO_LIBRARY
        return self.INSTALLED

    def translated_purpose(self) -> str:
        return QCoreApplication.translate("Preferences", self.purpose)


# ----------------------------------------------------------------------------------------------------------------------
class OptionalPackages:
    _packages = []

    @classmethod
    def register(cls, package: OptionalPackage):
        if package.name not in [x.name for x in cls._packages]:
            cls._packages.append(package)

    @classmethod
    def all(cls) -> list:
        return sorted(cls._packages, key=lambda x: x.name)

    # The command that installs what is missing for the Python that JAL runs with, '' if nothing is. 'packages' are
    # the OptionalPackage to look at, all if None
    @classmethod
    def install_command(cls, packages: list = None) -> str:
        packages = cls.all() if packages is None else packages
        missing = [x.name for x in packages if x.state() == OptionalPackage.MISSING]
        if not missing:
            return ''
        python = f'"{sys.executable}"' if ' ' in sys.executable else sys.executable
        return f"{python} -m pip install {' '.join(missing)}"


SettingsRegistry.register(SettingDescriptor(
    key="OptionalPackages",
    page=QT_TRANSLATE_NOOP("Preferences", "Optional packages"),
    label=QT_TRANSLATE_NOOP("Preferences", "Optional packages"),
    type=SettingType.Packages))

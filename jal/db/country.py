from jal.db.db import JalDB
from jal.db.settings import JalSettings
from jal.db.cache import DbCache


class JalCountry(JalDB):
    db_cache = DbCache()

    def __init__(self, country_id: int = 0, data: dict = None, search=False) -> None:
        super().__init__()
        self._id = country_id
        if self._valid_data(data):
            if search:
                self._id = self._find_country(data)
        self._data = self.db_cache.get_data(self._load_country_data, (self._id,))  # Load country data from cache or DB
        self._name = self._data['name'] if self._data is not None else None
        self._code = self._data['code'] if self._data is not None else None
        self._iso_code = self._data['iso_code'] if self._data is not None else None

    # Loads a single country row (as a dict) from the DB by its id, or None if there is no such country.
    # 'name' comes from the countries_ext view already localized to the current interface language.
    # Used as the loader function behind the shared DbCache (keyed by country id).
    @classmethod
    def _load_country_data(cls, country_id: int) -> dict:
        return cls._read("SELECT * FROM countries_ext WHERE id=:id", [(":id", country_id)], named=True)

    # Loads a country name in a specific (non-interface) language, or None if not translated.
    # Cached in the same shared DbCache (keyed by country id + language), so it is dropped
    # together with the rest of the cache on invalidate_cache() - e.g. on an interface language change.
    @classmethod
    def _load_country_name(cls, country_id: int, language: str) -> str:
        return cls._read(
            "SELECT c.name FROM country_names c LEFT JOIN languages l ON c.language_id=l.id "
            "WHERE country_id=:country_id AND l.language=:language",
            [(":country_id", country_id), (":language", language)])

    # Returns {id: name} of all countries, names in the current interface language and in their order
    @classmethod
    def names(cls) -> dict:
        query = cls._exec("SELECT id, name FROM countries_ext ORDER BY name")
        countries = {}
        while query.next():
            country_id, name = cls._read_record(query, cast=[int, str])
            countries[country_id] = name
        return countries

    # Returns [(id, code, name)] of all countries with names in the given language, sorted by name
    @classmethod
    def choices(cls, language: str) -> list:
        query = cls._exec("SELECT c.id, c.code, n.name FROM countries c JOIN country_names n ON n.country_id=c.id "
                          "JOIN languages l ON l.id=n.language_id WHERE l.language=:language AND c.id!=0 ORDER BY n.name",
                          [(":language", language)])
        countries = []
        while query.next():
            countries.append(tuple(cls._read_record(query, cast=[int, str, str])))
        return countries

    def id(self) -> int:
        return self._id

    # Returns country name in given language or in current interface language if no argument is given
    def name(self, language: str='') -> str:
        current_language = JalSettings().getLanguage()
        if not language or language == current_language:
            return self._name    # already loaded for current interface language via countries_ext
        return self.db_cache.get_data(self._load_country_name, (self._id, language))

    def code(self) -> str:
        return self._code

    def iso_code(self) -> str:
        return self._iso_code

    def _valid_data(self, data: dict) -> bool:
        if data is None:
            return False
        if 'code' not in data:
            return False
        return True

    def _find_country(self, data: dict) -> int:
        country_id = self._read("SELECT id FROM countries WHERE code=:code",
                                [(":code", data['code'])], check_unique=True)
        if country_id is None:
            return 0
        else:
            return country_id

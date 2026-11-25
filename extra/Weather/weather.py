import abc, pathlib, cairosvg, io, requests

from PIL import Image

from abstract.bases.log import LOG
from .exceptions import CityNotFound

from .config import CONFIG


class WeatherAPI(abc.ABC):
    def __init__(self, api_key: str, api_host: str = "https://devapi.qweather.com"):
        """
        Initializes the QWeather client with the provided API key.

        :param api_key: Your QWeather API key.
        :param api_host: Your QWeather API host (Console - Settings - API Host).
        """
        self.api_key = api_key
        self.api_host = api_host
        # 和风天气固定直连, 不吃系统/环境里的代理: trust_env=False 让 requests
        # 忽略 HTTP(S)_PROXY 等环境设置(以前是靠传 proxies={'http': None, ...})
        self.session = requests.Session()
        self.session.trust_env = False

    @abc.abstractmethod
    def get_weather(self, lat: float, lon: float) -> dict:
        """
        Fetches the current weather data for a specific location.

        :param lat: Latitude of the location.
        :param lon: Longitude of the location.

        :return: A dictionary containing the current weather data.
        """

    @abc.abstractmethod
    def get_weather_prediction(self, time: int, lat: float, lon: float, hourly: bool = False) -> dict:
        """
        Fetches weather predictions for a specific location.

        :param time: The number of days (1-10, default 7) or hours (1-240, default 24) to forecast.
        :param lat: Latitude of the location.
        :param lon: Longitude of the location.
        :param hourly: If True, fetches hourly predictions; otherwise, fetches daily predictions.

        :return: A dictionary containing the weather predictions (`hours` or `days`).
        """

    @abc.abstractmethod
    def search_city(self, city_name: str) -> dict:
        """
        Searches for a city by name and returns its geo lookup result.

        :param city_name: The name of the city to search for.

        :return: A dictionary containing the search results (`location` list with id/name/lat/lon...).
        """

    @abc.abstractmethod
    def get_icon(self, icon: int) -> bytes:
        """
        Fetches the weather icon image for a specific icon code.

        :param icon: The icon code representing the weather condition.

        :return: The binary content of the icon image (PNG).
        """

    @abc.abstractmethod
    def get_weather_prediction_minutely(self, coo: tuple[float, float] | str) -> dict:

        """
        Fetches the 5-minute interval weather predictions for specific coordinates.

        :param coo: Coordinates in (longitude, latitude) order, or a "lon,lat" string.
        :return: A dictionary containing the 5-minute interval weather predictions.
        """


class QWeatherAPI(WeatherAPI):
    """
    A class to interact with the QWeather API for weather data.

    Weather queries use the v1 endpoints, which take coordinates instead of a city ID,
    and authenticate with the `X-QW-Api-Key` header.
    """

    def __init__(self, api_key: str, api_host: str = "https://devapi.qweather.com"):
        super().__init__(api_key, api_host)
        self.session.headers = {
            'X-QW-Api-Key': api_key
        }

    def get_weather(self, lat: float, lon: float) -> dict:
        url = f"{self.api_host}/weather/v1/current/{lat}/{lon}"

        return self.session.get(url).json()

    def get_weather_prediction(self, time: int, lat: float, lon: float, hourly: bool = False) -> dict:
        url = f"{self.api_host}/weather/v1/{'hourly' if hourly else 'daily'}/{lat}/{lon}"

        params = {'hours': time} if hourly else {'days': time}

        return self.session.get(url, params=params).json()

    def get_weather_prediction_minutely(self, coo: tuple[float, float] | str) -> dict:
        # 处理坐标，确保小数位数不超过两位
        if not isinstance(coo, str):
            coo = f"{coo[0]:.2f},{coo[1]:.2f}"
        
        url = f"{self.api_host}/v7/minutely/5m"
        params = {
            'location': coo
        }

        return self.session.get(url, params=params).json()

    def search_city(self, city_name: str) -> dict:
        url = f"{self.api_host}/geo/v2/city/lookup"
        params = {
            'location': city_name
        }

        result = self.session.get(url, params=params).json()
        if result.get('code') != '200':
            match result['error']['title'].upper():
                case 'NO SUCH LOCATION':
                    raise CityNotFound(city_name)
                case other:
                    LOG.WAR(f'Unsupported error title: {other}')
                    raise Exception(f"Error searching city: {result['error']['title']}")

        return result

    def get_icon(self, icon: int) -> bytes:
        try:
            # 1. 读取本地天气图标包中的 SVG
            svg_bytes = (
                    pathlib.Path(__file__).parent / 'weather_icons' / f'{icon}.svg'
            ).read_bytes()

            # 2. 将 SVG 转换为 PNG
            png_bytes = cairosvg.svg2png(
                bytestring=svg_bytes,
                dpi=300,               # 保持高DPI
                output_width=200,      # 像素宽度（根据需要调整，如100-200）
                output_height=200      # 像素高度（与宽度一致，避免拉伸）
            )

            return png_bytes

        except Exception as e:
            LOG.WAR(f"SVG处理失败: {e}")
            # 创建内存缓冲区
            buffer = io.BytesIO()
            try:
                # 将图像保存到缓冲区，格式为PNG
                Image.new('RGB', (30, 30), color='gray').save(buffer, format='PNG')

                # 将缓冲区指针移到开始位置，读取字节数据
                buffer.seek(0)
                png_bytes = buffer.getvalue()  # 默认图

                return png_bytes
            finally:
                # 确保缓冲区关闭，释放资源
                buffer.close()


LOG.INF('Loading weather API...')
WEATHER_API = QWeatherAPI(**CONFIG.model_dump())
LOG.INF('Weather API loaded successfully.')

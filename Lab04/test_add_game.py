"""Браузерные проверки формы добавления игры по тест-кейсам ЛР № 2."""

import json
import os
import unittest
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg2
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait


class BasePage:
    def __init__(self, driver, base_url):
        self.driver = driver
        self.base_url = base_url
        self.wait = WebDriverWait(driver, 10)

    def open(self, path):
        self.driver.get(self.base_url + path)

    def visible(self, locator):
        return self.wait.until(EC.visibility_of_element_located(locator))

    def click(self, locator):
        self.wait.until(EC.element_to_be_clickable(locator)).click()

    def type(self, locator, text):
        field = self.visible(locator)
        field.clear()
        if text:
            field.send_keys(text)


class LoginPage(BasePage):
    _username = (By.ID, "username")
    _password = (By.ID, "password")
    _submit = (By.CSS_SELECTOR, "#loginForm button[type=submit]")

    def sign_in(self, username, password):
        self.open("/login")
        self.type(self._username, username)
        self.type(self._password, password)
        self.click(self._submit)
        self.wait.until(EC.url_contains("/profile"))


class AddGamePage(BasePage):
    _section = (By.CSS_SELECTOR, ".admin-category-card[onclick=\"showSection('games')\"] button")
    _add = (By.CSS_SELECTOR, "button[onclick='showAddGameModal()']")
    _modal = (By.ID, "add-game-modal")
    _title = (By.ID, "game-title")
    _price = (By.ID, "game-price")
    _submit = (By.CSS_SELECTOR, "#add-game-modal button[type=submit]")
    _error = (By.CSS_SELECTOR, ".custom-toast.error .custom-toast-message")
    _success = (By.CSS_SELECTOR, ".custom-toast.success .custom-toast-message")

    def open_form(self):
        self.open("/admin")
        self.click(self._section)
        self.click(self._add)
        self.visible(self._modal)

    def fill_form(self, title, price):
        self.type(self._title, title)
        self.type(self._price, price)
        for field_id, value in (
            ("game-description", "Тестовое описание"),
            ("game-image", self.base_url + "/static/favicon.svg"),
            ("game-age-rating", "16"),
            ("game-system-requirements", "Windows 10, 4 GB RAM"),
            ("game-trailer-url", "https://www.youtube.com/watch?v=UAO2urG23S4"),
        ):
            self.type((By.ID, field_id), value)

        for field_id, name in (
            ("game-platform-id", "Steam"),
            ("game-developer-id", "CD Projekt Red"),
            ("game-publisher-id", "CD Projekt"),
        ):
            Select(self.visible((By.ID, field_id))).select_by_visible_text(name)

        for genre in ("RPG", "Adventure"):
            self.click((By.XPATH, f"//*[@id='game-genre-list']/label[normalize-space(.)='{genre}']"))

    def submit(self):
        self.click(self._submit)

    def success_message(self):
        return self.visible(self._success).text

    def error_message(self):
        return self.visible(self._error).text

    def wait_closed(self):
        self.wait.until(EC.invisibility_of_element_located(self._modal))

    def modal_is_open(self):
        return self.visible(self._modal).is_displayed()

    def title_validation(self):
        field = self.visible(self._title)
        return self.driver.execute_script(
            "return [arguments[0].validity.valueMissing, arguments[0].validationMessage]",
            field,
        )

    def price_feedback(self):
        field = self.visible(self._price)
        invalid, message = self.driver.execute_script(
            "return [!arguments[0].validity.valid, arguments[0].validationMessage]",
            field,
        )
        return (True, message) if invalid and message else (False, self.error_message())


class GameDatabase:
    def __init__(self, dsn):
        self.dsn = dsn

    def rows(self, query, parameters=()):
        with closing(psycopg2.connect(self.dsn)) as connection, connection.cursor() as cursor:
            cursor.execute(query, parameters)
            return cursor.fetchall()

    def counts(self):
        return self.rows(
            "SELECT (SELECT COUNT(*) FROM games), "
            "(SELECT COUNT(*) FROM game_genres), (SELECT COUNT(*) FROM products)"
        )[0]

    def game_details(self, title):
        return self.rows(
            "SELECT g.title, g.base_price, g.age_rating, p.price, pt.name, "
            "ARRAY(SELECT j.name FROM game_genres gg JOIN genres j USING (genre_id) "
            "WHERE gg.game_id = g.game_id ORDER BY j.name) "
            "FROM games g JOIN products p USING (game_id) JOIN product_types pt USING (type_id) "
            "WHERE g.title = %s",
            (title,),
        )

    def delete_test_game(self, title):
        with closing(psycopg2.connect(self.dsn)) as connection, connection:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM games WHERE title = %s", (title,))


class AddGameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base_url = os.environ.get("LAB_BASE_URL", "http://127.0.0.1:55041").rstrip("/")
        cls.database = GameDatabase(os.environ["LAB_TEST_DSN"])
        if urlsplit(cls.base_url).hostname not in ("127.0.0.1", "localhost"):
            raise ValueError("Для прогона требуется локальный тестовый стенд.")
        cls.artifacts = Path(os.environ.get("LAB_SCREENSHOTS", "screenshots"))
        cls.artifacts.mkdir(parents=True, exist_ok=True)

    def setUp(self):
        options = webdriver.ChromeOptions()
        options.page_load_strategy = "eager"
        options.add_argument("--headless=new")
        options.add_argument("--window-size=1440,1000")
        options.add_argument("--lang=ru")
        options.set_capability("goog:loggingPrefs", {"performance": "ALL"})
        options.add_argument("--disable-background-networking")
        driver_path = os.environ.get("CHROMEDRIVER")
        service = Service(driver_path) if driver_path else Service()
        self.driver = webdriver.Chrome(service=service, options=options)
        self.addCleanup(self.driver.quit)
        login = LoginPage(self.driver, self.base_url)
        login.sign_in(os.environ["LAB_ADMIN_USERNAME"], os.environ["LAB_ADMIN_PASSWORD"])
        self.form = AddGamePage(self.driver, self.base_url)
        self.form.open_form()

    def screenshot(self, case_id):
        self.driver.save_screenshot(str(self.artifacts / (case_id + ".png")))

    def game_creation_requests(self):
        requests = []
        for entry in self.driver.get_log("performance"):
            event = json.loads(entry["message"])["message"]
            if event["method"] == "Network.requestWillBeSent":
                request = event["params"]["request"]
                if request["method"] == "POST" and urlsplit(request["url"]).path == "/api/admin/games":
                    requests.append(request)
        return requests

    def test_TC_GAME_001_create_with_all_fields(self):
        title = f"Hollow Knight LR4 {uuid4().hex[:8]}"
        self.addCleanup(self.database.delete_test_game, title)
        before = self.database.counts()
        self.form.fill_form(title, "14.99")
        self.form.submit()
        message = self.form.success_message()
        self.form.wait_closed()
        self.screenshot("TC-GAME-001")
        self.assertEqual(message, "Игра успешно добавлена!")
        self.assertEqual(
            self.database.game_details(title),
            [(title, Decimal("14.99"), "16+", Decimal("14.99"), "key", ["Adventure", "RPG"])],
        )
        self.assertEqual(self.database.counts(), tuple(a + b for a, b in zip(before, (1, 2, 1))))

    def test_TC_GAME_004_reject_negative_price(self):
        before = self.database.counts()
        title = f"Negative Price Test LR4 {uuid4().hex[:8]}"
        self.addCleanup(self.database.delete_test_game, title)
        self.form.fill_form(title, "-0.01")
        self.form.submit()
        native, feedback = self.form.price_feedback()
        self.screenshot("TC-GAME-004")
        self.assertEqual(self.database.counts(), before)
        self.assertEqual(self.database.game_details(title), [])
        if "psycopg2" in feedback.lower() or "[sql:" in feedback.lower():
            self.fail("Игра не сохранена. Интерфейс показал техническое исключение PostgreSQL.")
        if not native:
            self.assertRegex(feedback.lower(), r"цен[аы].*(отрицательн|не меньше|не менее|≥)")

    def test_TC_GAME_005_reject_empty_title(self):
        before = self.database.counts()
        self.form.fill_form("", "10.00")
        self.game_creation_requests()
        self.form.submit()
        missing, message = self.form.title_validation()
        self.screenshot("TC-GAME-005")
        self.assertTrue(missing)
        self.assertTrue(message)
        self.assertEqual(self.game_creation_requests(), [])
        self.assertTrue(self.form.modal_is_open())
        print(f"\nTC-GAME-005: valueMissing={missing}, подсказка Chrome: {message!r}, POST отсутствует.")
        self.assertEqual(self.database.counts(), before)

    def test_TC_GAME_006_reject_spaces_only_title(self):
        before = self.database.counts()
        self.form.fill_form(" " * 5, "10.00")
        self.form.submit()
        feedback = self.form.error_message()
        self.screenshot("TC-GAME-006")
        self.assertEqual(feedback, "Ошибка: Название обязательно")
        self.assertTrue(self.form.modal_is_open())
        self.assertEqual(self.database.counts(), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)

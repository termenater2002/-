import secrets, os
from playwright.sync_api import sync_playwright


def test_browser():
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        p = browser.new_page(viewport={"width": 390, "height": 844})
        p.set_default_timeout(45000)
        p.on("pageerror", lambda e: print(e.name, flush=True))
        p.on("dialog", lambda d: d.accept())

        def click(name):
            p.get_by_text(name, exact=True).first.click()

        def file():
            p.locator("#file").set_input_files(
                os.getenv("TEST_IMAGE", "/tmp/cactus.jpg")
            )

        try:
            p.goto(os.environ["TEST_URL"])
            click("Создать аккаунт")
            p.locator("[name=email]").fill(secrets.token_hex(12) + "@example.com")
            p.locator("[name=password]").fill(secrets.token_urlsafe(15))
            click("Зарегистрироваться")
            click("＋ Добавить кактус")
            file()
            p.locator("#result").wait_for()
            p.locator("#name").fill("Сфера")
            p.locator("#species").select_option(label="Echinocactus grusonii")
            click("Сохранить")
            p.get_by_text("История · 1").wait_for()
            file()
            click("Добавить фото")
            p.get_by_text("История · 2").wait_for()
            click("Анализ")
            p.get_by_text("Наблюдения по снимку").wait_for()
            for box in p.locator("input[type=checkbox]").all():
                box.check()
            click("Создать GIF")
            p.locator("img[id^=v]").wait_for()
            p.wait_for_function(
                "document.querySelector('img[id^=v]')?.naturalWidth === 720"
            )
            print("mobile GIF visible", flush=True)
            for box in p.locator("input[type=checkbox]").all():
                box.check()
            click("Создать таймлапс")
            p.locator("video").wait_for()
            print("mobile video visible", flush=True)
            click("Советы")
            click("Отметить прочитанным")
            p.get_by_text("Прочитано").wait_for()
            click("Коллекция")
            click("Открыть профиль")
            click("Удалить кактус")
            click("Профиль")
            click("Выйти из аккаунта")
            p.get_by_text("Вход").wait_for()
            print("browser ok")
        finally:
            print(p.locator("body").inner_text()[:350])
            browser.close()


if __name__ == "__main__":
    test_browser()

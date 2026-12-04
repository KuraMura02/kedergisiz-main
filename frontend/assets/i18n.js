/* i18n — main language Russian; architecture allows Kazakh + English. */
const I18N = {
  ru: {
    appName: "KEDERGІSІZ AI",
    tagline: "Доступная навигация Кызылорды",
    searchPlaceholder: "Найти здание или организацию…",
    search: "Найти",
    filterAll: "Все статусы",
    filterAccessible: "Доступные",
    filterPartial: "Частично доступные",
    filterInaccessible: "Недоступные",
    filterUncertain: "Не проверено",
    buildRoute: "Построить доступный маршрут",
    checkEntranceAI: "Загрузить фото для AI-анализа",
    reports: "Обращения",
    saved: "Сохранённые",
    cabinet: "Кабинет",
    admin: "Админ-панель",
    login: "Войти",
    logout: "Выйти",
    legend: "Легенда",
    accessible: "Доступно",
    partially_accessible: "Частично доступно",
    inaccessible: "Недоступно",
    uncertain: "Не проверено",
    obstacle: "Препятствие",
    crossingBad: "Переход без пониженного бордюра",
    crossingGood: "Переход с пониженным бордюром",
    altEntrance: "Альтернативный вход",
    ramp: "Пандус",
    stairs: "Лестница",
    unverified: "Не проверено человеком",
    demo: "Тестовые данные",
    // building card
    name: "Название", address: "Адрес", status: "Статус доступности", photos: "Фотографии и AI-анализ",
    barriers: "Обнаруженные препятствия", lastChecked: "Дата последней проверки", source: "Источник",
    aiReport: "Отчёт AI", contact: "Контакт организации", noContact: "Контакт не подтверждён",
    reportProblem: "Сообщить о проблеме", savePlace: "Сохранить объект", saved_ok: "Сохранено",
    entrances: "Входы", mainEntrance: "Главный вход", alternativeEntrance: "Альтернативный вход",
    instructions: "Инструкция", requiresCall: "Может потребоваться звонок охране",
    requiresAssistance: "Может потребоваться помощь сотрудника", call: "Позвонить",
    routeTo: "Маршрут сюда", org: "Организация", streetView: "Street View",
    notVerifiedNote: "Непроверенные данные не гарантируют доступность.",
    aiPendingNote: "AI-анализ не подтверждён человеком.",
    // route
    routePanel: "Доступный маршрут", origin: "Откуда", destination: "Куда",
    useMyLocation: "Моё местоположение", profile: "Профиль", wheelchair: "Инвалидная коляска",
    reducedMobility: "Ограниченная мобильность", pickOnMap: "Выбрать на карте", buildRoute: "Построить маршрут",
    notFullyVerified: "Маршрут не проверен полностью", fullyVerified: "Маршрут проверен",
    estimated: "оценка по доступным данным", distance: "Расстояние", warnings: "Предупреждения",
    chosenEntrance: "Выбранный вход", kerbLowered: "Пониженный бордюр", unknown: "неизвестно",
    // AI panel
    aiPanel: "Проверить вход с помощью AI", uploadPhoto: "Загрузить фото входа",
    analyze: "Анализировать", aiUnavailable: "AI-сервис недоступен. Попробуйте позже. Карта и объекты работают.",
    aiResult: "Результат AI", attachBuilding: "Привязать к зданию", analyzing: "Анализируем…",
    confidence: "Уверенность", recommendations: "Рекомендации", limitations: "Ограничения",
    // report
    reportPanel: "Сообщить о проблеме", building: "Здание", category: "Категория",
    description: "Описание", photo: "Фотография", geolocation: "Геолокация", useMyLocationBtn: "Определить моё местоположение",
    contactOptional: "Контакт (по желанию)", send: "Отправить", cancel: "Отмена",
    reportSent: "Обращение принято", number: "Номер", reportStatusNote:
      "Статусы: Новое → На проверке → Передано организации → Решается → Решено / Отклонено с объяснением.",
    notSentToAkimat: "Обращение зарегистрировано в системе KEDERGІSІZ. Мы не заявляем отправку в акимат без реальной интеграции.",
    // misc
    loading: "Загрузка…", error: "Ошибка", close: "Закрыть", noResults: "Ничего не найдено",
    demoNote: "",
    lineKnown: "Маршрут: есть данные об участке", lineUnknown: "Маршрут: данных нет (пунктир)", lineBarrier: "Маршрут: препятствие",
  },
  // Kazakh skeleton — architecture ready; falls back to Russian for missing keys.
  kk: { appName: "KEDERGІSІZ AI", search: "Іздеу", login: "Кіру", logout: "Шығу", reports: "Өтініштер", close: "Жабу" },
  // English skeleton.
  en: { appName: "KEDERGІSІZ AI", search: "Search", login: "Sign in", logout: "Sign out", reports: "Reports", close: "Close" },
};

let LANG = (typeof localStorage !== "undefined" && localStorage.getItem("lang")) || "ru";
export function setLang(l) { LANG = l; if (typeof localStorage !== "undefined") localStorage.setItem("lang", l); }
export function getLang() { return LANG; }
export function t(key) {
  return (I18N[LANG] && I18N[LANG][key]) ?? I18N.ru[key] ?? key;
}
export function statusLabel(s) { return t(s) || s; }

"""Templated translations for the static scaffolding around tool-generated
user-facing messages (the "human_feedback" ToolMessages shown directly to
the user — see msg_type in src.agent.tools.common and friends).

The LLM-generated *content* embedded in these messages (an insight's prose,
a dataset-selection `reason`, a chart title, …) is already produced in the
conversation language by threading `language` into the relevant prompts
(see src.agent.language). This module covers everything else: the fixed
labels and sentences those tools wrap around that content (e.g. "Key
Finding:", "No dataset selected: …"), which would otherwise always render
in English regardless of conversation language.

Pre-built translations cover the languages users can select as a profile
preference (see src.api.user_profile_configs.languages.LANGUAGES) plus a
broader set of commonly query-detected languages. Any other language falls
back to translating the English template on the fly via the small model,
once per (key, language) for the life of the process.
"""

from typing import Optional

from src.agent.language import DEFAULT_LANGUAGE, language_name
from src.agent.llms import SMALL_MODEL
from src.shared.logging_config import get_logger

logger = get_logger(__name__)

# Message id -> {language code -> template}. Every language's template must
# accept the same `{placeholder}` names as the "en" entry.
MESSAGES: dict[str, dict[str, str]] = {
    "analyst.generated_charts": {
        "en": "Generated {count} chart(s)",
        "es": "Se generaron {count} gráfico(s)",
        "fr": "{count} graphique(s) généré(s)",
        "pt": "Foram gerados {count} gráfico(s)",
        "id": "{count} bagan dibuat",
        "de": "{count} Diagramm(e) erstellt",
        "it": "{count} grafico/i generato/i",
        "nl": "{count} grafiek(en) gegenereerd",
        "ru": "Создано {count} график(ов)",
        "zh": "已生成 {count} 个图表",
        "ar": "تم إنشاء {count} مخطط(ات)",
        "hi": "{count} चार्ट बनाए गए",
        "vi": "Đã tạo {count} biểu đồ",
        "sw": "Chati {count} zimetengenezwa",
        "tr": "{count} grafik oluşturuldu",
    },
    "analyst.key_finding": {
        "en": "Key Finding: {text}",
        "es": "Hallazgo clave: {text}",
        "fr": "Constat clé : {text}",
        "pt": "Principal constatação: {text}",
        "id": "Temuan utama: {text}",
        "de": "Wichtigste Erkenntnis: {text}",
        "it": "Risultato principale: {text}",
        "nl": "Belangrijkste bevinding: {text}",
        "ru": "Ключевой вывод: {text}",
        "zh": "关键发现：{text}",
        "ar": "أهم استنتاج: {text}",
        "hi": "मुख्य निष्कर्ष: {text}",
        "vi": "Phát hiện chính: {text}",
        "sw": "Ugunduzi mkuu: {text}",
        "tr": "Önemli bulgu: {text}",
    },
    "analyst.chart_label": {
        "en": "Chart {idx}: {title}",
        "es": "Gráfico {idx}: {title}",
        "fr": "Graphique {idx} : {title}",
        "pt": "Gráfico {idx}: {title}",
        "id": "Bagan {idx}: {title}",
        "de": "Diagramm {idx}: {title}",
        "it": "Grafico {idx}: {title}",
        "nl": "Grafiek {idx}: {title}",
        "ru": "График {idx}: {title}",
        "zh": "图表 {idx}：{title}",
        "ar": "المخطط {idx}: {title}",
        "hi": "चार्ट {idx}: {title}",
        "vi": "Biểu đồ {idx}: {title}",
        "sw": "Chati {idx}: {title}",
        "tr": "Grafik {idx}: {title}",
    },
    "analyst.curated_only_insight": {
        "en": "Standard {dataset_name} charts for {area}, {period}.",
        "es": "Gráficos estándar de {dataset_name} para {area}, {period}.",
        "fr": "Graphiques standard de {dataset_name} pour {area}, {period}.",
        "pt": "Gráficos padrão de {dataset_name} para {area}, {period}.",
        "id": "Bagan standar {dataset_name} untuk {area}, {period}.",
        "zh": "{area} {period} 的 {dataset_name} 标准图表。",
    },
    # The fixed caption of a curated chart in the agent: no figures. The
    # filters are the context layer and the canopy cover threshold of the
    # pull, joined with ", ".
    "analyst.curated_caption": {
        "en": "Standard {dataset_name} charts for {area}, {period}.",
        "es": "Gráficos estándar de {dataset_name} para {area}, {period}.",
        "fr": "Graphiques standard de {dataset_name} pour {area}, {period}.",
        "pt": "Gráficos padrão de {dataset_name} para {area}, {period}.",
        "id": "Bagan standar {dataset_name} untuk {area}, {period}.",
    },
    "analyst.curated_caption_filtered": {
        "en": "Standard {dataset_name} charts for {area}, {period} ({filters}).",
        "es": "Gráficos estándar de {dataset_name} para {area}, {period} ({filters}).",
        "fr": "Graphiques standard de {dataset_name} pour {area}, {period} ({filters}).",
        "pt": "Gráficos padrão de {dataset_name} para {area}, {period} ({filters}).",
        "id": "Bagan standar {dataset_name} untuk {area}, {period} ({filters}).",
    },
    "analyst.filter_canopy_cover": {
        "en": "canopy cover ≥ {threshold}%",
        "es": "cobertura de copa ≥ {threshold}%",
        "fr": "couvert arboré ≥ {threshold} %",
        "pt": "cobertura de copa ≥ {threshold}%",
        "id": "tutupan kanopi ≥ {threshold}%",
    },
    "context_layer.primary_forest": {
        "en": "primary forest",
        "es": "bosque primario",
        "fr": "forêt primaire",
        "pt": "floresta primária",
        "id": "hutan primer",
    },
    "context_layer.intact_forest": {
        "en": "intact forest",
        "es": "bosque intacto",
        "fr": "forêt intacte",
        "pt": "floresta intacta",
        "id": "hutan utuh",
    },
    "context_layer.natural_forest": {
        "en": "natural forest",
        "es": "bosque natural",
        "fr": "forêt naturelle",
        "pt": "floresta natural",
        "id": "hutan alam",
    },
    "analyst.dataset_cautions_header": {
        "en": "Dataset cautions:",
        "es": "Advertencias del conjunto de datos:",
        "fr": "Mises en garde sur le jeu de données :",
        "pt": "Ressalvas do conjunto de dados:",
        "id": "Peringatan dataset:",
        "de": "Hinweise zum Datensatz:",
        "it": "Avvertenze sul set di dati:",
        "nl": "Waarschuwingen bij de dataset:",
        "ru": "Предостережения по набору данных:",
        "zh": "数据集注意事项：",
        "ar": "تحذيرات مجموعة البيانات:",
        "hi": "डेटासेट सावधानियाँ:",
        "vi": "Lưu ý về bộ dữ liệu:",
        "sw": "Tahadhari za dataset:",
        "tr": "Veri kümesi uyarıları:",
    },
    "analyst.chart_data_none": {
        "en": "(no data)",
        "es": "(sin datos)",
        "fr": "(aucune donnée)",
        "pt": "(sem dados)",
        "id": "(tidak ada data)",
        "de": "(keine Daten)",
        "it": "(nessun dato)",
        "nl": "(geen gegevens)",
        "ru": "(нет данных)",
        "zh": "（无数据）",
        "ar": "(لا توجد بيانات)",
        "hi": "(कोई डेटा नहीं)",
        "vi": "(không có dữ liệu)",
        "sw": "(hakuna data)",
        "tr": "(veri yok)",
    },
    "analyst.chart_data_meta_only": {
        "en": "({rows} rows, all meta-columns)",
        "es": "({rows} filas, todas columnas meta)",
        "fr": "({rows} lignes, colonnes uniquement méta)",
        "pt": "({rows} linhas, todas colunas meta)",
        "id": "({rows} baris, semua kolom meta)",
        "de": "({rows} Zeilen, nur Meta-Spalten)",
        "it": "({rows} righe, tutte colonne meta)",
        "nl": "({rows} rijen, allemaal meta-kolommen)",
        "ru": "({rows} строк, все столбцы метаданных)",
        "zh": "（{rows} 行，均为元数据列）",
        "ar": "({rows} صف، جميعها أعمدة وصفية)",
        "hi": "({rows} पंक्तियाँ, सभी मेटा-कॉलम)",
        "vi": "({rows} hàng, toàn cột meta)",
        "sw": "(safu {rows}, safu wima zote za meta)",
        "tr": "({rows} satır, tümü meta sütun)",
    },
    "analyst.chart_data_table_header": {
        "en": "Data ({rows} rows, {cols} cols):",
        "es": "Datos ({rows} filas, {cols} columnas):",
        "fr": "Données ({rows} lignes, {cols} colonnes) :",
        "pt": "Dados ({rows} linhas, {cols} colunas):",
        "id": "Data ({rows} baris, {cols} kolom):",
        "de": "Daten ({rows} Zeilen, {cols} Spalten):",
        "it": "Dati ({rows} righe, {cols} colonne):",
        "nl": "Gegevens ({rows} rijen, {cols} kolommen):",
        "ru": "Данные ({rows} строк, {cols} столбцов):",
        "zh": "数据（{rows} 行，{cols} 列）：",
        "ar": "البيانات ({rows} صف، {cols} عمود):",
        "hi": "डेटा ({rows} पंक्तियाँ, {cols} कॉलम):",
        "vi": "Dữ liệu ({rows} hàng, {cols} cột):",
        "sw": "Data (safu {rows}, safu wima {cols}):",
        "tr": "Veri ({rows} satır, {cols} sütun):",
    },
    "analyst.chart_data_stats_header": {
        "en": "Data ({rows} rows) — per-column stats:",
        "es": "Datos ({rows} filas) — estadísticas por columna:",
        "fr": "Données ({rows} lignes) — statistiques par colonne :",
        "pt": "Dados ({rows} linhas) — estatísticas por coluna:",
        "id": "Data ({rows} baris) — statistik per kolom:",
        "de": "Daten ({rows} Zeilen) — Statistik je Spalte:",
        "it": "Dati ({rows} righe) — statistiche per colonna:",
        "nl": "Gegevens ({rows} rijen) — statistieken per kolom:",
        "ru": "Данные ({rows} строк) — статистика по столбцам:",
        "zh": "数据（{rows} 行)——按列统计：",
        "ar": "البيانات ({rows} صف) — إحصاءات لكل عمود:",
        "hi": "डेटा ({rows} पंक्तियाँ) — प्रति-कॉलम आँकड़े:",
        "vi": "Dữ liệu ({rows} hàng) — thống kê theo cột:",
        "sw": "Data (safu {rows}) — takwimu za kila safu wima:",
        "tr": "Veri ({rows} satır) — sütun bazlı istatistikler:",
    },
    "analyst.chart_data_no_numeric": {
        "en": "(no numeric values)",
        "es": "(sin valores numéricos)",
        "fr": "(aucune valeur numérique)",
        "pt": "(sem valores numéricos)",
        "id": "(tidak ada nilai numerik)",
        "de": "(keine numerischen Werte)",
        "it": "(nessun valore numerico)",
        "nl": "(geen numerieke waarden)",
        "ru": "(нет числовых значений)",
        "zh": "（无数值）",
        "ar": "(لا توجد قيم رقمية)",
        "hi": "(कोई संख्यात्मक मान नहीं)",
        "vi": "(không có giá trị số)",
        "sw": "(hakuna thamani za nambari)",
        "tr": "(sayısal değer yok)",
    },
    "analyst.chart_data_stats": {
        "en": "min {min}, max {max}, mean {mean}",
        "es": "mín {min}, máx {max}, media {mean}",
        "fr": "min {min}, max {max}, moyenne {mean}",
        "pt": "mín {min}, máx {max}, média {mean}",
        "id": "min {min}, maks {max}, rata-rata {mean}",
        "de": "min {min}, max {max}, Mittelwert {mean}",
        "it": "min {min}, max {max}, media {mean}",
        "nl": "min {min}, max {max}, gemiddelde {mean}",
        "ru": "мин {min}, макс {max}, среднее {mean}",
        "zh": "最小 {min}，最大 {max}，平均 {mean}",
        "ar": "الأدنى {min}، الأعلى {max}، المتوسط {mean}",
        "hi": "न्यूनतम {min}, अधिकतम {max}, माध्य {mean}",
        "vi": "tối thiểu {min}, tối đa {max}, trung bình {mean}",
        "sw": "kima cha chini {min}, kima cha juu {max}, wastani {mean}",
        "tr": "min {min}, maks {max}, ortalama {mean}",
    },
    "analyst.chart_data_distinct": {
        "en": "{count} distinct values ({samples})",
        "es": "{count} valores distintos ({samples})",
        "fr": "{count} valeurs distinctes ({samples})",
        "pt": "{count} valores distintos ({samples})",
        "id": "{count} nilai berbeda ({samples})",
        "de": "{count} verschiedene Werte ({samples})",
        "it": "{count} valori distinti ({samples})",
        "nl": "{count} unieke waarden ({samples})",
        "ru": "{count} уникальных значений ({samples})",
        "zh": "{count} 个不同值（{samples}）",
        "ar": "{count} قيمة مميزة ({samples})",
        "hi": "{count} विशिष्ट मान ({samples})",
        "vi": "{count} giá trị khác nhau ({samples})",
        "sw": "thamani tofauti {count} ({samples})",
        "tr": "{count} farklı değer ({samples})",
    },
    "pick_dataset.no_single_match": {
        "en": "No single dataset directly matches the query. {reason}",
        "es": "Ningún conjunto de datos único coincide directamente con la consulta. {reason}",
        "fr": "Aucun jeu de données unique ne correspond directement à la requête. {reason}",
        "pt": "Nenhum conjunto de dados único corresponde diretamente à consulta. {reason}",
        "id": "Tidak ada satu dataset pun yang secara langsung cocok dengan permintaan ini. {reason}",
        "de": "Kein einzelner Datensatz passt direkt zur Anfrage. {reason}",
        "it": "Nessun singolo set di dati corrisponde direttamente alla richiesta. {reason}",
        "nl": "Geen enkele dataset komt direct overeen met de vraag. {reason}",
        "ru": "Ни один набор данных не полностью соответствует запросу. {reason}",
        "zh": "没有单一数据集直接匹配该查询。{reason}",
        "ar": "لا توجد مجموعة بيانات واحدة تطابق الاستعلام مباشرة. {reason}",
        "hi": "कोई एक डेटासेट सीधे प्रश्न से मेल नहीं खाता। {reason}",
        "vi": "Không có bộ dữ liệu nào khớp trực tiếp với yêu cầu. {reason}",
        "sw": "Hakuna dataset moja inayolingana moja kwa moja na ombi hili. {reason}",
        "tr": "Sorguya doğrudan uyan tek bir veri kümesi yok. {reason}",
    },
    "pick_dataset.closest_options_header": {
        "en": "Here are the closest available options:",
        "es": "Estas son las opciones disponibles más cercanas:",
        "fr": "Voici les options disponibles les plus proches :",
        "pt": "Aqui estão as opções disponíveis mais próximas:",
        "id": "Berikut ini adalah opsi yang tersedia paling mendekati:",
        "de": "Hier sind die nächstgelegenen verfügbaren Optionen:",
        "it": "Ecco le opzioni disponibili più vicine:",
        "nl": "Hier zijn de meest geschikte beschikbare opties:",
        "ru": "Вот наиболее подходящие доступные варианты:",
        "zh": "以下是最接近的可用选项：",
        "ar": "فيما يلي أقرب الخيارات المتاحة:",
        "hi": "यहाँ निकटतम उपलब्ध विकल्प दिए गए हैं:",
        "vi": "Đây là các lựa chọn khả dụng gần nhất:",
        "sw": "Hizi ni chaguo zilizo karibu zaidi zinazopatikana:",
        "tr": "İşte en yakın mevcut seçenekler:",
    },
    "pick_dataset.no_match": {
        "en": "No dataset selected: {reason}",
        "es": "No se seleccionó ningún conjunto de datos: {reason}",
        "fr": "Aucun jeu de données sélectionné : {reason}",
        "pt": "Nenhum conjunto de dados selecionado: {reason}",
        "id": "Tidak ada dataset yang dipilih: {reason}",
        "de": "Kein Datensatz ausgewählt: {reason}",
        "it": "Nessun set di dati selezionato: {reason}",
        "nl": "Geen dataset geselecteerd: {reason}",
        "ru": "Набор данных не выбран: {reason}",
        "zh": "未选择数据集：{reason}",
        "ar": "لم يتم اختيار مجموعة بيانات: {reason}",
        "hi": "कोई डेटासेट चयनित नहीं: {reason}",
        "vi": "Không có bộ dữ liệu nào được chọn: {reason}",
        "sw": "Hakuna dataset iliyochaguliwa: {reason}",
        "tr": "Veri kümesi seçilmedi: {reason}",
    },
    "pick_dataset.retrieval_unavailable": {
        "en": "No dataset could be matched to this request. Please rephrase it, or ask about a different topic.",
        "es": "No se pudo asociar ningún conjunto de datos a esta solicitud. Reformúlela o consulte sobre otro tema.",
        "fr": "Aucun jeu de données ne correspond à cette demande. Veuillez la reformuler ou poser une question sur un autre sujet.",
        "pt": "Nenhum conjunto de dados corresponde a esta solicitação. Reformule-a ou pergunte sobre outro tema.",
        "id": "Tidak ada dataset yang cocok dengan permintaan ini. Ubah kalimatnya, atau tanyakan topik lain.",
        "de": "Zu dieser Anfrage passt kein Datensatz. Formulieren Sie sie neu, oder fragen Sie zu einem anderen Thema.",
        "it": "Nessun set di dati corrisponde a questa richiesta. Riformularla oppure chiedere di un altro argomento.",
        "nl": "Geen dataset past bij deze vraag. Formuleer de vraag anders, of vraag naar een ander onderwerp.",
        "ru": "Для этого запроса не найден подходящий набор данных. Переформулируйте запрос или спросите о другой теме.",
        "zh": "没有数据集与此请求匹配。请重新表述，或询问其他主题。",
        "ar": "لا توجد مجموعة بيانات تطابق هذا الطلب. أعد صياغته، أو اسأل عن موضوع آخر.",
        "hi": "इस अनुरोध से कोई डेटासेट मेल नहीं खाता। कृपया इसे दूसरे शब्दों में लिखें, या किसी अन्य विषय के बारे में पूछें।",
        "vi": "Không có bộ dữ liệu nào khớp với yêu cầu này. Vui lòng diễn đạt lại, hoặc hỏi về một chủ đề khác.",
        "sw": "Hakuna dataset inayolingana na ombi hili. Tafadhali liandike kwa maneno mengine, au uliza kuhusu mada nyingine.",
        "tr": "Bu isteğe uyan bir veri kümesi yok. Lütfen isteği yeniden yazın veya başka bir konu sorun.",
    },
    "pull_data.date_out_of_range": {
        "en": "The requested date range ({start_date} to {end_date}) is outside the available range for {dataset_name} (available: {available_start} to {available_end}). Please choose dates within this range.",
        "es": "El rango de fechas solicitado ({start_date} a {end_date}) está fuera del rango disponible para {dataset_name} (disponible: {available_start} a {available_end}). Por favor, elija fechas dentro de este rango.",
        "fr": "La plage de dates demandée ({start_date} à {end_date}) est hors de la plage disponible pour {dataset_name} (disponible : {available_start} à {available_end}). Veuillez choisir des dates dans cette plage.",
        "pt": "O intervalo de datas solicitado ({start_date} a {end_date}) está fora do intervalo disponível para {dataset_name} (disponível: {available_start} a {available_end}). Escolha datas dentro desse intervalo.",
        "id": "Rentang tanggal yang diminta ({start_date} hingga {end_date}) berada di luar rentang yang tersedia untuk {dataset_name} (tersedia: {available_start} hingga {available_end}). Silakan pilih tanggal dalam rentang ini.",
        "de": "Der angeforderte Zeitraum ({start_date} bis {end_date}) liegt außerhalb des verfügbaren Bereichs für {dataset_name} (verfügbar: {available_start} bis {available_end}). Bitte wählen Sie Daten innerhalb dieses Bereichs.",
        "it": "L'intervallo di date richiesto ({start_date} - {end_date}) è fuori dall'intervallo disponibile per {dataset_name} (disponibile: {available_start} - {available_end}). Scegliere date comprese in questo intervallo.",
        "nl": "De opgevraagde periode ({start_date} tot {end_date}) valt buiten het beschikbare bereik voor {dataset_name} (beschikbaar: {available_start} tot {available_end}). Kies data binnen dit bereik.",
        "ru": "Запрошенный диапазон дат ({start_date}–{end_date}) выходит за пределы доступного диапазона для {dataset_name} (доступно: {available_start}–{available_end}). Пожалуйста, выберите даты в пределах этого диапазона.",
        "zh": "请求的日期范围（{start_date} 至 {end_date}）超出了 {dataset_name} 的可用范围（可用：{available_start} 至 {available_end}）。请选择该范围内的日期。",
        "ar": "نطاق التواريخ المطلوب ({start_date} إلى {end_date}) يقع خارج النطاق المتاح لـ {dataset_name} (المتاح: {available_start} إلى {available_end}). يرجى اختيار تواريخ ضمن هذا النطاق.",
        "hi": "अनुरोधित तिथि सीमा ({start_date} से {end_date}) {dataset_name} के लिए उपलब्ध सीमा से बाहर है (उपलब्ध: {available_start} से {available_end})। कृपया इस सीमा के भीतर तिथियाँ चुनें।",
        "vi": "Khoảng thời gian yêu cầu ({start_date} đến {end_date}) nằm ngoài phạm vi khả dụng của {dataset_name} (khả dụng: {available_start} đến {available_end}). Vui lòng chọn ngày trong phạm vi này.",
        "sw": "Kipindi cha tarehe kilichoombwa ({start_date} hadi {end_date}) kiko nje ya kipindi kinachopatikana kwa {dataset_name} (kinachopatikana: {available_start} hadi {available_end}). Tafadhali chagua tarehe ndani ya kipindi hiki.",
        "tr": "İstenen tarih aralığı ({start_date} - {end_date}), {dataset_name} için mevcut aralığın dışında (mevcut: {available_start} - {available_end}). Lütfen bu aralıktaki tarihleri seçin.",
    },
    "pull_data.no_data": {
        "en": "No data found for the selected AOIs and dataset {dataset_name}.",
        "es": "No se encontraron datos para las áreas de interés seleccionadas y el conjunto de datos {dataset_name}.",
        "fr": "Aucune donnée trouvée pour les zones d'intérêt sélectionnées et le jeu de données {dataset_name}.",
        "pt": "Nenhum dado encontrado para as áreas de interesse selecionadas e o conjunto de dados {dataset_name}.",
        "id": "Tidak ada data yang ditemukan untuk AOI yang dipilih dan dataset {dataset_name}.",
        "de": "Für die ausgewählten Interessengebiete und den Datensatz {dataset_name} wurden keine Daten gefunden.",
        "it": "Nessun dato trovato per le aree di interesse selezionate e il set di dati {dataset_name}.",
        "nl": "Geen gegevens gevonden voor de geselecteerde interessegebieden en dataset {dataset_name}.",
        "ru": "Данные не найдены для выбранных зон интереса и набора данных {dataset_name}.",
        "zh": "未找到所选兴趣区域和数据集 {dataset_name} 的数据。",
        "ar": "لم يتم العثور على بيانات للمناطق المحددة ومجموعة البيانات {dataset_name}.",
        "hi": "चयनित AOI और डेटासेट {dataset_name} के लिए कोई डेटा नहीं मिला।",
        "vi": "Không tìm thấy dữ liệu cho các khu vực quan tâm đã chọn và bộ dữ liệu {dataset_name}.",
        "sw": "Hakuna data iliyopatikana kwa AOI zilizochaguliwa na dataset {dataset_name}.",
        "tr": "Seçilen ilgi alanları ve {dataset_name} veri kümesi için veri bulunamadı.",
    },
    "pull_data.dataset_not_available": {
        "en": "{dataset_name} is not available.",
    },
    "pull_data.single_area_only": {
        "en": "Horizon shows {dataset_name} for one area at a time. It does not yet support comparing or ranking areas. Please choose one area.",
        "es": "Horizon muestra {dataset_name} de una área a la vez. Aún no admite comparar ni clasificar áreas. Elija un área.",
        "fr": "Horizon affiche {dataset_name} pour une seule zone à la fois. La comparaison ou le classement des zones n'est pas encore pris en charge. Veuillez choisir une zone.",
        "pt": "O Horizon mostra {dataset_name} para uma área de cada vez. Ainda não é possível comparar ou classificar áreas. Escolha uma área.",
        "id": "Horizon menampilkan {dataset_name} untuk satu area dalam satu waktu. Perbandingan atau peringkat antar area belum didukung. Silakan pilih satu area.",
        "zh": "Horizon 每次只能显示一个区域的 {dataset_name}，暂不支持区域比较或排名。请选择一个区域。",
    },
    "pull_data.no_aoi": {
        "en": "No area of interest selected. Run pick_aoi before pulling data.",
        "es": "No se seleccionó ningún área de interés. Ejecute pick_aoi antes de extraer datos.",
        "fr": "Aucune zone d'intérêt sélectionnée. Exécutez pick_aoi avant d'extraire des données.",
        "pt": "Nenhuma área de interesse selecionada. Execute pick_aoi antes de extrair dados.",
        "id": "Tidak ada AOI yang dipilih. Jalankan pick_aoi sebelum menarik data.",
        "de": "Kein Interessengebiet ausgewählt. Führen Sie pick_aoi aus, bevor Sie Daten abrufen.",
        "it": "Nessuna area di interesse selezionata. Eseguire pick_aoi prima di estrarre i dati.",
        "nl": "Geen interessegebied geselecteerd. Voer pick_aoi uit voordat u gegevens ophaalt.",
        "ru": "Зона интереса не выбрана. Выполните pick_aoi перед загрузкой данных.",
        "zh": "未选择兴趣区域。请先运行 pick_aoi，然后再提取数据。",
        "ar": "لم يتم تحديد منطقة اهتمام. قم بتشغيل pick_aoi قبل سحب البيانات.",
        "hi": "कोई AOI चयनित नहीं है। डेटा प्राप्त करने से पहले pick_aoi चलाएँ।",
        "vi": "Chưa chọn khu vực quan tâm. Chạy pick_aoi trước khi lấy dữ liệu.",
        "sw": "Hakuna AOI iliyochaguliwa. Tekeleza pick_aoi kabla ya kuvuta data.",
        "tr": "İlgi alanı seçilmedi. Veri çekmeden önce pick_aoi'yi çalıştırın.",
    },
    "pull_data.no_dataset": {
        "en": "No dataset selected. Run pick_dataset before pulling data.",
        "es": "No se seleccionó ningún conjunto de datos. Ejecute pick_dataset antes de extraer datos.",
        "fr": "Aucun jeu de données sélectionné. Exécutez pick_dataset avant d'extraire des données.",
        "pt": "Nenhum conjunto de dados selecionado. Execute pick_dataset antes de extrair dados.",
        "id": "Tidak ada dataset yang dipilih. Jalankan pick_dataset sebelum menarik data.",
        "de": "Kein Datensatz ausgewählt. Führen Sie pick_dataset aus, bevor Sie Daten abrufen.",
        "it": "Nessun set di dati selezionato. Eseguire pick_dataset prima di estrarre i dati.",
        "nl": "Geen dataset geselecteerd. Voer pick_dataset uit voordat u gegevens ophaalt.",
        "ru": "Набор данных не выбран. Выполните pick_dataset перед загрузкой данных.",
        "zh": "未选择数据集。请先运行 pick_dataset，然后再提取数据。",
        "ar": "لم يتم تحديد مجموعة بيانات. قم بتشغيل pick_dataset قبل سحب البيانات.",
        "hi": "कोई डेटासेट चयनित नहीं है। डेटा प्राप्त करने से पहले pick_dataset चलाएँ।",
        "vi": "Chưa chọn bộ dữ liệu. Chạy pick_dataset trước khi lấy dữ liệu.",
        "sw": "Hakuna dataset iliyochaguliwa. Tekeleza pick_dataset kabla ya kuvuta data.",
        "tr": "Veri kümesi seçilmedi. Veri çekmeden önce pick_dataset'i çalıştırın.",
    },
    "show_imagery.no_aoi": {
        "en": "No AOI selected. Run pick_aoi before requesting satellite imagery.",
        "es": "No se seleccionó ningún área de interés. Ejecute pick_aoi antes de solicitar imágenes satelitales.",
        "fr": "Aucune zone d'intérêt sélectionnée. Exécutez pick_aoi avant de demander des images satellite.",
        "pt": "Nenhuma área de interesse selecionada. Execute pick_aoi antes de solicitar imagens de satélite.",
        "id": "Tidak ada AOI yang dipilih. Jalankan pick_aoi sebelum meminta citra satelit.",
        "de": "Kein Interessengebiet ausgewählt. Führen Sie pick_aoi aus, bevor Sie Satellitenbilder anfordern.",
        "it": "Nessuna area di interesse selezionata. Eseguire pick_aoi prima di richiedere immagini satellitari.",
        "nl": "Geen interessegebied geselecteerd. Voer pick_aoi uit voordat u satellietbeelden aanvraagt.",
        "ru": "Зона интереса не выбрана. Выполните pick_aoi перед запросом спутниковых снимков.",
        "zh": "未选择兴趣区域。请先运行 pick_aoi，然后再请求卫星图像。",
        "ar": "لم يتم تحديد منطقة اهتمام. قم بتشغيل pick_aoi قبل طلب صور الأقمار الصناعية.",
        "hi": "कोई AOI चयनित नहीं है। उपग्रह इमेजरी का अनुरोध करने से पहले pick_aoi चलाएँ।",
        "vi": "Chưa chọn khu vực quan tâm. Chạy pick_aoi trước khi yêu cầu ảnh vệ tinh.",
        "sw": "Hakuna AOI iliyochaguliwa. Tekeleza pick_aoi kabla ya kuomba picha za setelaiti.",
        "tr": "İlgi alanı seçilmedi. Uydu görüntüsü istemeden önce pick_aoi'yi çalıştırın.",
    },
    "show_imagery.invalid_date": {
        "en": "Invalid target_date '{target_date}'. Use YYYY-MM-DD.",
        "es": "target_date no válido '{target_date}'. Use el formato AAAA-MM-DD.",
        "fr": "target_date invalide '{target_date}'. Utilisez le format AAAA-MM-JJ.",
        "pt": "target_date inválido '{target_date}'. Use o formato AAAA-MM-DD.",
        "id": "target_date tidak valid '{target_date}'. Gunakan format YYYY-MM-DD.",
        "de": "Ungültiges target_date '{target_date}'. Verwenden Sie JJJJ-MM-TT.",
        "it": "target_date non valido '{target_date}'. Usare il formato AAAA-MM-GG.",
        "nl": "Ongeldige target_date '{target_date}'. Gebruik JJJJ-MM-DD.",
        "ru": "Недопустимая дата target_date '{target_date}'. Используйте формат ГГГГ-ММ-ДД.",
        "zh": "target_date 无效 '{target_date}'。请使用 YYYY-MM-DD 格式。",
        "ar": "target_date غير صالح '{target_date}'. استخدم التنسيق YYYY-MM-DD.",
        "hi": "अमान्य target_date '{target_date}'। YYYY-MM-DD प्रारूप का उपयोग करें।",
        "vi": "target_date không hợp lệ '{target_date}'. Sử dụng định dạng YYYY-MM-DD.",
        "sw": "target_date batili '{target_date}'. Tumia muundo wa YYYY-MM-DD.",
        "tr": "Geçersiz target_date '{target_date}'. YYYY-AA-GG biçimini kullanın.",
    },
    # The AOI names of the area refusal, cut short: a global query names
    # about 200 countries.
    "show_imagery.aoi_names_more": {
        "en": "{names} and {count} more",
        "es": "{names} y {count} más",
        "fr": "{names} et {count} autres",
        "pt": "{names} e mais {count}",
        "id": "{names} dan {count} lainnya",
        "de": "{names} und {count} weitere",
        "it": "{names} e altri {count}",
        "nl": "{names} en {count} andere",
        "ru": "{names} и ещё {count}",
        "zh": "{names} 及另外 {count} 个区域",
        "ar": "{names} و{count} أخرى",
        "hi": "{names} और {count} अन्य",
        "vi": "{names} và {count} khu vực khác",
        "sw": "{names} na mengine {count}",
        "tr": "{names} ve {count} alan daha",
    },
    "show_imagery.aoi_too_large": {
        "en": "{aois} spreads over an area of about {area_km2} km². Sentinel-2 imagery is available only for areas that spread over {limit_km2} km² or less, so no imagery is shown. Pick a smaller area, such as a municipality, a protected area or a part of it.",
        "es": "{aois} se extiende sobre un área de unos {area_km2} km². Las imágenes Sentinel-2 solo están disponibles para áreas que se extienden sobre {limit_km2} km² o menos, por lo que no se muestran imágenes. Elija un área más pequeña, como un municipio, un área protegida o una parte de ella.",
        "fr": "{aois} s'étend sur une zone d'environ {area_km2} km². L'imagerie Sentinel-2 n'est disponible que pour les zones qui s'étendent sur {limit_km2} km² ou moins : aucune image n'est affichée. Choisissez une zone plus petite, par exemple une commune, une aire protégée ou une partie de celle-ci.",
        "pt": "{aois} se estende por uma área de cerca de {area_km2} km². As imagens Sentinel-2 estão disponíveis apenas para áreas que se estendem por {limit_km2} km² ou menos, por isso nenhuma imagem é exibida. Escolha uma área menor, como um município, uma área protegida ou uma parte dela.",
        "id": "{aois} membentang di atas area sekitar {area_km2} km². Citra Sentinel-2 hanya tersedia untuk area yang membentang {limit_km2} km² atau kurang, jadi tidak ada citra yang ditampilkan. Pilih area yang lebih kecil, seperti kabupaten, kawasan lindung, atau bagiannya.",
        "de": "{aois} erstreckt sich über ein Gebiet von etwa {area_km2} km². Sentinel-2-Bilder gibt es nur für Gebiete, die sich über {limit_km2} km² oder weniger erstrecken, daher werden keine Bilder angezeigt. Wählen Sie ein kleineres Gebiet, etwa eine Gemeinde, ein Schutzgebiet oder einen Teil davon.",
        "it": "{aois} si estende su un'area di circa {area_km2} km². Le immagini Sentinel-2 sono disponibili solo per aree che si estendono su {limit_km2} km² o meno, quindi non viene mostrata alcuna immagine. Scegli un'area più piccola, come un comune, un'area protetta o una sua parte.",
        "nl": "{aois} strekt zich uit over een gebied van ongeveer {area_km2} km². Sentinel-2-beelden zijn alleen beschikbaar voor gebieden die zich over {limit_km2} km² of minder uitstrekken, dus er worden geen beelden getoond. Kies een kleiner gebied, zoals een gemeente, een beschermd gebied of een deel ervan.",
        "ru": "{aois} охватывает территорию около {area_km2} км². Снимки Sentinel-2 доступны только для территорий, охватывающих не более {limit_km2} км², поэтому снимки не показаны. Выберите меньшую территорию, например муниципалитет, охраняемую территорию или её часть.",
        "zh": "{aois} 分布范围约 {area_km2} 平方公里。Sentinel-2 影像仅适用于分布范围不超过 {limit_km2} 平方公里的区域，因此未显示影像。请选择较小的区域，例如一个市镇、一个保护区或其中的一部分。",
        "ar": "يمتد {aois} على منطقة تبلغ نحو {area_km2} كم². صور Sentinel-2 متاحة فقط للمناطق التي تمتد على {limit_km2} كم² أو أقل، لذلك لا تُعرض أي صور. اختر منطقة أصغر، مثل بلدية أو منطقة محمية أو جزء منها.",
        "hi": "{aois} लगभग {area_km2} किमी² क्षेत्र में फैला है। Sentinel-2 इमेजरी केवल उन क्षेत्रों के लिए उपलब्ध है जो {limit_km2} किमी² या उससे कम में फैले हैं, इसलिए कोई इमेजरी नहीं दिखाई गई। कोई छोटा क्षेत्र चुनें, जैसे कोई नगरपालिका, कोई संरक्षित क्षेत्र या उसका कोई हिस्सा।",
        "vi": "{aois} trải rộng trên một vùng khoảng {area_km2} km². Ảnh Sentinel-2 chỉ có cho khu vực trải rộng tối đa {limit_km2} km², nên không có ảnh nào được hiển thị. Hãy chọn một khu vực nhỏ hơn, chẳng hạn một huyện, một khu bảo tồn hoặc một phần của nó.",
        "sw": "{aois} imeenea juu ya eneo la takriban km² {area_km2}. Picha za Sentinel-2 zinapatikana tu kwa maeneo yaliyoenea juu ya km² {limit_km2} au chini, kwa hivyo hakuna picha inayoonyeshwa. Chagua eneo dogo, kama manispaa, eneo lililohifadhiwa au sehemu yake.",
        "tr": "{aois} yaklaşık {area_km2} km²'lik bir alana yayılıyor. Sentinel-2 görüntüleri yalnızca {limit_km2} km² veya daha küçük bir alana yayılan bölgeler için kullanılabilir, bu yüzden görüntü gösterilmiyor. Daha küçük bir alan seçin, örneğin bir belediye, bir koruma alanı veya bunun bir parçası.",
    },
    "show_imagery.success_client": {
        "en": "Sentinel-2 imagery for {aois} around {target_date} (±{window_days} days, under {cloud_cover}% cloud cover) is shown on the map.",
        "es": "Las imágenes Sentinel-2 de {aois} alrededor del {target_date} (±{window_days} días, menos del {cloud_cover}% de nubes) se muestran en el mapa.",
        "fr": "L'imagerie Sentinel-2 de {aois} autour du {target_date} (±{window_days} jours, moins de {cloud_cover} % de nuages) est affichée sur la carte.",
        "pt": "As imagens Sentinel-2 de {aois} por volta de {target_date} (±{window_days} dias, menos de {cloud_cover}% de nuvens) estão exibidas no mapa.",
        "id": "Citra Sentinel-2 untuk {aois} sekitar {target_date} (±{window_days} hari, tutupan awan di bawah {cloud_cover}%) ditampilkan di peta.",
        "de": "Sentinel-2-Bilder für {aois} um den {target_date} (±{window_days} Tage, unter {cloud_cover} % Bewölkung) werden auf der Karte angezeigt.",
        "it": "Le immagini Sentinel-2 di {aois} intorno al {target_date} (±{window_days} giorni, nuvolosità inferiore al {cloud_cover}%) sono mostrate sulla mappa.",
        "nl": "Sentinel-2-beelden van {aois} rond {target_date} (±{window_days} dagen, minder dan {cloud_cover}% bewolking) worden op de kaart getoond.",
        "ru": "Снимки Sentinel-2 для {aois} около {target_date} (±{window_days} дн., облачность менее {cloud_cover}%) показаны на карте.",
        "zh": "{aois} 在 {target_date} 前后（±{window_days} 天，云量低于 {cloud_cover}%）的 Sentinel-2 影像已显示在地图上。",
        "ar": "تُعرض على الخريطة صور Sentinel-2 لـ {aois} حول {target_date} (±{window_days} يومًا، غطاء سحابي أقل من {cloud_cover}%).",
        "hi": "{aois} के लिए {target_date} के आसपास (±{window_days} दिन, {cloud_cover}% से कम बादल) की Sentinel-2 इमेजरी मानचित्र पर दिखाई गई है।",
        "vi": "Ảnh Sentinel-2 cho {aois} quanh ngày {target_date} (±{window_days} ngày, mây dưới {cloud_cover}%) đang hiển thị trên bản đồ.",
        "sw": "Picha za Sentinel-2 za {aois} karibu na {target_date} (±siku {window_days}, mawingu chini ya {cloud_cover}%) zinaonyeshwa kwenye ramani.",
        "tr": "{aois} için {target_date} civarındaki (±{window_days} gün, %{cloud_cover} altında bulut örtüsü) Sentinel-2 görüntüleri haritada gösteriliyor.",
    },
    "pick_aoi.no_place": {
        "en": "I couldn't identify a place in your request. Which area would you like me to analyze?",
        "es": "No pude identificar un lugar en su solicitud. ¿Qué área le gustaría que analice?",
        "fr": "Je n'ai pas pu identifier de lieu dans votre demande. Quelle zone souhaitez-vous que j'analyse ?",
        "pt": "Não consegui identificar um local em sua solicitação. Qual área você gostaria que eu analisasse?",
        "id": "Saya tidak dapat mengidentifikasi lokasi dalam permintaan Anda. Area mana yang ingin Anda analisis?",
        "de": "Ich konnte in Ihrer Anfrage keinen Ort erkennen. Welches Gebiet möchten Sie analysiert haben?",
        "it": "Non sono riuscito a identificare un luogo nella tua richiesta. Quale area vorresti che analizzassi?",
        "nl": "Ik kon geen locatie in uw verzoek herkennen. Welk gebied wilt u dat ik analyseer?",
        "ru": "Не удалось определить место в вашем запросе. Какую область вы хотите проанализировать?",
        "zh": "我无法在您的请求中识别出地点。您希望我分析哪个区域？",
        "ar": "لم أتمكن من تحديد مكان في طلبك. أي منطقة تريد أن أحللها؟",
        "hi": "मैं आपके अनुरोध में कोई स्थान पहचान नहीं सका। आप चाहते हैं कि मैं किस क्षेत्र का विश्लेषण करूँ?",
        "vi": "Tôi không thể xác định địa điểm trong yêu cầu của bạn. Bạn muốn tôi phân tích khu vực nào?",
        "sw": "Sikuweza kutambua mahali katika ombi lako. Ungependa nichanganue eneo gani?",
        "tr": "İsteğinizde bir yer belirleyemedim. Hangi alanı analiz etmemi istersiniz?",
    },
    "pick_aoi.no_matching_aois": {
        "en": "No matching AOIs were found for your request. Try a broader place name or choose a different subregion type.",
        "es": "No se encontraron áreas de interés que coincidan con su solicitud. Intente con un nombre de lugar más amplio o elija un tipo de subregión diferente.",
        "fr": "Aucune zone d'intérêt correspondante n'a été trouvée pour votre demande. Essayez un nom de lieu plus large ou choisissez un autre type de sous-région.",
        "pt": "Nenhuma área de interesse correspondente foi encontrada para sua solicitação. Tente um nome de local mais amplo ou escolha um tipo de subregião diferente.",
        "id": "Tidak ditemukan AOI yang cocok untuk permintaan Anda. Coba nama tempat yang lebih luas atau pilih jenis subregion yang berbeda.",
        "de": "Für Ihre Anfrage wurden keine passenden Interessengebiete gefunden. Versuchen Sie einen allgemeineren Ortsnamen oder wählen Sie einen anderen Subregionstyp.",
        "it": "Non è stata trovata alcuna area di interesse corrispondente alla richiesta. Provare con un nome di luogo più generico o scegliere un tipo di sottoregione diverso.",
        "nl": "Er zijn geen overeenkomende interessegebieden gevonden voor uw verzoek. Probeer een bredere plaatsnaam of kies een ander subregiotype.",
        "ru": "Подходящие зоны интереса для вашего запроса не найдены. Попробуйте более широкое название места или выберите другой тип подрегиона.",
        "zh": "未找到与您的请求匹配的兴趣区域。请尝试使用更广泛的地名，或选择不同的子区域类型。",
        "ar": "لم يتم العثور على مناطق اهتمام مطابقة لطلبك. جرّب اسم مكان أوسع أو اختر نوع منطقة فرعية مختلف.",
        "hi": "आपके अनुरोध के लिए कोई मिलान AOI नहीं मिला। एक व्यापक स्थान नाम आज़माएँ या एक अलग उपक्षेत्र प्रकार चुनें।",
        "vi": "Không tìm thấy khu vực quan tâm phù hợp với yêu cầu của bạn. Hãy thử một tên địa danh rộng hơn hoặc chọn loại khu vực phụ khác.",
        "sw": "Hakuna AOI zinazolingana zilizopatikana kwa ombi lako. Jaribu jina la mahali pana zaidi au chagua aina tofauti ya subregion.",
        "tr": "İsteğinizle eşleşen ilgi alanı bulunamadı. Daha genel bir yer adı deneyin veya farklı bir alt bölge türü seçin.",
    },
    "pick_aoi.multiple_sources": {
        "en": "Found multiple sources of AOIs, which is not supported. Please select only one source.",
        "es": "Se encontraron múltiples fuentes de áreas de interés, lo cual no es compatible. Seleccione solo una fuente.",
        "fr": "Plusieurs sources de zones d'intérêt ont été trouvées, ce qui n'est pas pris en charge. Veuillez sélectionner une seule source.",
        "pt": "Foram encontradas várias fontes de áreas de interesse, o que não é suportado. Selecione apenas uma fonte.",
        "id": "Ditemukan beberapa sumber AOI, yang tidak didukung. Silakan pilih hanya satu sumber.",
        "de": "Es wurden mehrere Quellen für Interessengebiete gefunden, was nicht unterstützt wird. Bitte wählen Sie nur eine Quelle aus.",
        "it": "Sono state trovate più fonti di aree di interesse, il che non è supportato. Selezionare solo una fonte.",
        "nl": "Er zijn meerdere bronnen van interessegebieden gevonden, wat niet wordt ondersteund. Selecteer slechts één bron.",
        "ru": "Найдено несколько источников зон интереса, что не поддерживается. Пожалуйста, выберите только один источник.",
        "zh": "发现多个兴趣区域来源，这不受支持。请仅选择一个来源。",
        "ar": "تم العثور على مصادر متعددة لمناطق الاهتمام، وهذا غير مدعوم. يرجى اختيار مصدر واحد فقط.",
        "hi": "AOI के कई स्रोत मिले, जो समर्थित नहीं है। कृपया केवल एक स्रोत चुनें।",
        "vi": "Đã tìm thấy nhiều nguồn khu vực quan tâm, điều này không được hỗ trợ. Vui lòng chỉ chọn một nguồn.",
        "sw": "Vyanzo vingi vya AOI vimepatikana, ambavyo havisaidiwi. Tafadhali chagua chanzo kimoja tu.",
        "tr": "Birden fazla ilgi alanı kaynağı bulundu, bu desteklenmiyor. Lütfen yalnızca bir kaynak seçin.",
    },
    "pick_aoi.too_many_subregions": {
        "en": "Found {count} subregions, which is too many to process efficiently. Please narrow down your search by either:\n1. Being more specific with the AOI selection (choose a smaller area)\n2. Being more specific with the subregion query (e.g., 'kbas' instead of 'areas')\nFor optimal performance, please limit results to under {subregion_limit} subregions for KBA, WDPA, and Indigenous Lands, or under {subregion_limit_admin} for other area types.",
        "es": "Se encontraron {count} subregiones, lo cual es demasiado para procesar de forma eficiente. Reduzca su búsqueda de una de estas formas:\n1. Siendo más específico con la selección del área de interés (elija un área más pequeña)\n2. Siendo más específico con la consulta de subregión (por ejemplo, 'kbas' en lugar de 'áreas')\nPara un rendimiento óptimo, limite los resultados a menos de {subregion_limit} subregiones para KBA, WDPA y Tierras Indígenas, o menos de {subregion_limit_admin} para otros tipos de área.",
        "fr": "{count} sous-régions trouvées, ce qui est trop pour un traitement efficace. Veuillez affiner votre recherche en :\n1. Étant plus précis dans la sélection de la zone d'intérêt (choisissez une zone plus petite)\n2. Étant plus précis dans la requête de sous-région (par exemple, « kbas » au lieu de « zones »)\nPour des performances optimales, limitez les résultats à moins de {subregion_limit} sous-régions pour les KBA, WDPA et terres autochtones, ou à moins de {subregion_limit_admin} pour les autres types de zones.",
        "pt": "Foram encontradas {count} subregiões, o que é demais para processar com eficiência. Restrinja sua busca de uma das seguintes formas:\n1. Sendo mais específico na seleção da área de interesse (escolha uma área menor)\n2. Sendo mais específico na consulta de subregião (por exemplo, 'kbas' em vez de 'áreas')\nPara um desempenho ideal, limite os resultados a menos de {subregion_limit} subregiões para KBA, WDPA e Terras Indígenas, ou menos de {subregion_limit_admin} para outros tipos de área.",
        "id": "Ditemukan {count} subregion, yang terlalu banyak untuk diproses secara efisien. Persempit pencarian Anda dengan salah satu cara berikut:\n1. Lebih spesifik dalam pemilihan AOI (pilih area yang lebih kecil)\n2. Lebih spesifik dalam kueri subregion (misalnya, 'kbas' bukan 'areas')\nUntuk performa optimal, batasi hasil hingga kurang dari {subregion_limit} subregion untuk KBA, WDPA, dan Wilayah Adat, atau kurang dari {subregion_limit_admin} untuk jenis area lainnya.",
        "de": "Es wurden {count} Subregionen gefunden, was zu viele für eine effiziente Verarbeitung sind. Bitte grenzen Sie Ihre Suche ein, indem Sie entweder:\n1. Die AOI-Auswahl präzisieren (ein kleineres Gebiet wählen)\n2. Die Subregionsabfrage präzisieren (z. B. 'kbas' statt 'areas')\nFür optimale Leistung begrenzen Sie die Ergebnisse bitte auf unter {subregion_limit} Subregionen für KBA, WDPA und indigene Gebiete, oder unter {subregion_limit_admin} für andere Gebietstypen.",
        "it": "Sono state trovate {count} sottoregioni, un numero troppo elevato per un'elaborazione efficiente. Restringere la ricerca:\n1. Essendo più specifici nella selezione dell'area di interesse (scegliere un'area più piccola)\n2. Essendo più specifici nella query di sottoregione (ad es. 'kbas' invece di 'areas')\nPer prestazioni ottimali, limitare i risultati a meno di {subregion_limit} sottoregioni per KBA, WDPA e terre indigene, o a meno di {subregion_limit_admin} per altri tipi di area.",
        "nl": "Er zijn {count} subregio's gevonden, wat te veel is om efficiënt te verwerken. Verklein uw zoekopdracht door:\n1. Specifieker te zijn met de AOI-selectie (kies een kleiner gebied)\n2. Specifieker te zijn met de subregiovraag (bijv. 'kbas' in plaats van 'areas')\nBeperk voor optimale prestaties de resultaten tot minder dan {subregion_limit} subregio's voor KBA, WDPA en inheemse gebieden, of minder dan {subregion_limit_admin} voor andere gebiedstypen.",
        "ru": "Найдено {count} подрегионов — это слишком много для эффективной обработки. Сузьте поиск, выполнив одно из следующего:\n1. Уточните выбор зоны интереса (выберите меньшую область)\n2. Уточните запрос по подрегиону (например, 'kbas' вместо 'areas')\nДля оптимальной производительности ограничьте результаты до менее {subregion_limit} подрегионов для KBA, WDPA и земель коренных народов, или менее {subregion_limit_admin} для других типов территорий.",
        "zh": "找到 {count} 个子区域，数量过多，无法高效处理。请通过以下方式缩小搜索范围：\n1. 更具体地选择兴趣区域（选择较小的区域）\n2. 更具体地设置子区域查询（例如使用 'kbas' 而不是 'areas'）\n为获得最佳性能，请将 KBA、WDPA 和原住民土地的结果限制在 {subregion_limit} 个子区域以内，其他区域类型限制在 {subregion_limit_admin} 个以内。",
        "ar": "تم العثور على {count} منطقة فرعية، وهذا عدد كبير جدًا لمعالجته بكفاءة. يرجى تضييق نطاق البحث عبر:\n1. تحديد منطقة الاهتمام بمزيد من الدقة (اختر منطقة أصغر)\n2. تحديد استعلام المنطقة الفرعية بمزيد من الدقة (مثل استخدام 'kbas' بدلاً من 'areas')\nللحصول على أفضل أداء، يرجى تحديد النتائج إلى أقل من {subregion_limit} منطقة فرعية لـ KBA و WDPA وأراضي السكان الأصليين، أو أقل من {subregion_limit_admin} لأنواع المناطق الأخرى.",
        "hi": "{count} उपक्षेत्र मिले, जो कुशलता से संसाधित करने के लिए बहुत अधिक हैं। कृपया अपनी खोज को इनमें से किसी एक तरीके से सीमित करें:\n1. AOI चयन में अधिक विशिष्ट बनें (छोटा क्षेत्र चुनें)\n2. उपक्षेत्र क्वेरी में अधिक विशिष्ट बनें (जैसे, 'areas' के बजाय 'kbas')\nसर्वोत्तम प्रदर्शन के लिए, कृपया परिणामों को KBA, WDPA और स्वदेशी भूमि के लिए {subregion_limit} से कम उपक्षेत्रों, या अन्य क्षेत्र प्रकारों के लिए {subregion_limit_admin} से कम तक सीमित करें।",
        "vi": "Đã tìm thấy {count} khu vực phụ, quá nhiều để xử lý hiệu quả. Vui lòng thu hẹp tìm kiếm của bạn bằng cách:\n1. Cụ thể hơn trong việc chọn khu vực quan tâm (chọn khu vực nhỏ hơn)\n2. Cụ thể hơn trong truy vấn khu vực phụ (ví dụ: 'kbas' thay vì 'areas')\nĐể có hiệu suất tối ưu, vui lòng giới hạn kết quả dưới {subregion_limit} khu vực phụ đối với KBA, WDPA và vùng đất bản địa, hoặc dưới {subregion_limit_admin} đối với các loại khu vực khác.",
        "sw": "Subregion {count} zimepatikana, ambazo ni nyingi sana kuchakatwa kwa ufanisi. Tafadhali punguza utafutaji wako kwa mojawapo ya njia hizi:\n1. Kuwa mahususi zaidi katika uchaguzi wa AOI (chagua eneo dogo zaidi)\n2. Kuwa mahususi zaidi katika swali la subregion (mfano, 'kbas' badala ya 'areas')\nKwa utendaji bora, tafadhali punguza matokeo hadi chini ya subregion {subregion_limit} kwa KBA, WDPA, na Ardhi za Wenyeji, au chini ya {subregion_limit_admin} kwa aina nyingine za maeneo.",
        "tr": "{count} alt bölge bulundu, bu verimli işlemek için çok fazla. Lütfen aramanızı şu şekillerden biriyle daraltın:\n1. İlgi alanı seçiminde daha spesifik olun (daha küçük bir alan seçin)\n2. Alt bölge sorgusunda daha spesifik olun (örneğin 'areas' yerine 'kbas')\nEn iyi performans için lütfen sonuçları KBA, WDPA ve Yerli Toprakları için {subregion_limit} alt bölgenin altında, diğer alan türleri için {subregion_limit_admin} altında sınırlayın.",
    },
    "pick_aoi.too_many_concessions": {
        "en": "There are more than {limit} concessions in this area. That is too many to process, so I cannot give a figure or a count for them. To continue, narrow down to a smaller area (for example, a province or a district), or select one concession on the map.",
        "es": "Hay más de {limit} concesiones en esta área. Son demasiadas para procesarlas, por lo que no puedo dar una cifra ni un recuento. Para continuar, limite la búsqueda a un área más pequeña (por ejemplo, una provincia o un distrito) o seleccione una concesión en el mapa.",
        "fr": "Il y a plus de {limit} concessions dans cette zone. C'est trop pour les traiter, je ne peux donc pas donner de chiffre ni de décompte. Pour continuer, limitez la recherche à une zone plus petite (par exemple, une province ou un district) ou sélectionnez une concession sur la carte.",
        "pt": "Há mais de {limit} concessões nesta área. São demais para processar, por isso não posso fornecer um valor nem uma contagem. Para continuar, restrinja a uma área menor (por exemplo, uma província ou um distrito) ou selecione uma concessão no mapa.",
        "id": "Ada lebih dari {limit} konsesi di area ini. Jumlah itu terlalu banyak untuk diproses, jadi saya tidak dapat memberikan angka atau jumlahnya. Untuk melanjutkan, persempit ke area yang lebih kecil (misalnya, provinsi atau kabupaten), atau pilih satu konsesi di peta.",
        "de": "In diesem Gebiet gibt es mehr als {limit} Konzessionen. Das sind zu viele für die Verarbeitung, daher kann ich weder einen Wert noch eine Anzahl angeben. Grenzen Sie die Suche auf ein kleineres Gebiet ein (zum Beispiel eine Provinz oder einen Bezirk) oder wählen Sie eine Konzession auf der Karte aus.",
        "it": "In quest'area ci sono più di {limit} concessioni. Sono troppe da elaborare, quindi non posso fornire un valore né un conteggio. Per continuare, restringere a un'area più piccola (ad esempio una provincia o un distretto) oppure selezionare una concessione sulla mappa.",
        "nl": "Er liggen meer dan {limit} concessies in dit gebied. Dat zijn er te veel om te verwerken, dus ik kan geen waarde of aantal geven. Beperk de zoekopdracht tot een kleiner gebied (bijvoorbeeld een provincie of een district) of selecteer één concessie op de kaart.",
        "ru": "В этом районе более {limit} концессий. Это слишком много для обработки, поэтому я не могу привести ни значение, ни их количество. Чтобы продолжить, сузьте поиск до меньшей области (например, провинции или района) или выберите одну концессию на карте.",
        "zh": "该区域内有超过 {limit} 个特许经营区，数量过多，无法处理，因此我无法提供数值或数量。如需继续，请缩小到更小的区域（例如省或区县），或在地图上选择一个特许经营区。",
        "ar": "يوجد أكثر من {limit} امتياز في هذه المنطقة. هذا عدد كبير جدًا للمعالجة، لذا لا يمكنني تقديم رقم أو عدد لها. للمتابعة، ضيّق النطاق إلى منطقة أصغر (مثل محافظة أو مقاطعة)، أو اختر امتيازًا واحدًا على الخريطة.",
        "hi": "इस क्षेत्र में {limit} से अधिक रियायतें हैं। इन्हें संसाधित करने के लिए यह संख्या बहुत अधिक है, इसलिए मैं इनके लिए कोई आंकड़ा या गिनती नहीं दे सकता। आगे बढ़ने के लिए, किसी छोटे क्षेत्र तक सीमित करें (जैसे कोई प्रांत या ज़िला), या मानचित्र पर एक रियायत चुनें।",
        "vi": "Khu vực này có hơn {limit} khu nhượng quyền. Số lượng này quá nhiều để xử lý, vì vậy tôi không thể đưa ra số liệu hay số đếm. Để tiếp tục, hãy thu hẹp xuống một khu vực nhỏ hơn (ví dụ: một tỉnh hoặc một huyện), hoặc chọn một khu nhượng quyền trên bản đồ.",
        "sw": "Kuna zaidi ya makubaliano {limit} katika eneo hili. Ni mengi mno kuchakatwa, kwa hivyo siwezi kutoa takwimu wala idadi yake. Ili kuendelea, punguza hadi eneo dogo zaidi (kwa mfano, mkoa au wilaya), au chagua makubaliano moja kwenye ramani.",
        "tr": "Bu alanda {limit} üzerinde imtiyaz alanı var. Bu, işlenemeyecek kadar fazla, bu yüzden bir değer veya sayı veremiyorum. Devam etmek için daha küçük bir alana daraltın (örneğin bir il veya ilçe) ya da haritada bir imtiyaz alanı seçin.",
    },
    "pick_aoi.named_concession": {
        "en": "I cannot search for a concession by its name yet. To analyse it, show the concessions layer on the map and click the concession to select it.",
        "es": "Todavía no puedo buscar una concesión por su nombre. Para analizarla, muestre la capa de concesiones en el mapa y haga clic en la concesión para seleccionarla.",
        "fr": "Je ne peux pas encore rechercher une concession par son nom. Pour l'analyser, affichez la couche des concessions sur la carte et cliquez sur la concession pour la sélectionner.",
        "pt": "Ainda não consigo buscar uma concessão pelo nome. Para analisá-la, mostre a camada de concessões no mapa e clique na concessão para selecioná-la.",
        "id": "Saya belum dapat mencari konsesi berdasarkan namanya. Untuk menganalisisnya, tampilkan lapisan konsesi di peta dan klik konsesi tersebut untuk memilihnya.",
        "de": "Ich kann noch nicht nach einer Konzession anhand ihres Namens suchen. Um sie zu analysieren, blenden Sie die Konzessionsebene auf der Karte ein und klicken Sie auf die Konzession, um sie auszuwählen.",
        "it": "Non posso ancora cercare una concessione per nome. Per analizzarla, mostrare il livello delle concessioni sulla mappa e fare clic sulla concessione per selezionarla.",
        "nl": "Ik kan nog niet op naam naar een concessie zoeken. Om deze te analyseren, toont u de concessielaag op de kaart en klikt u op de concessie om deze te selecteren.",
        "ru": "Я пока не могу искать концессию по названию. Чтобы проанализировать её, включите слой концессий на карте и нажмите на концессию, чтобы выбрать её.",
        "zh": "我暂时无法按名称搜索特许经营区。如需分析，请在地图上显示特许经营区图层，然后点击该特许经营区进行选择。",
        "ar": "لا يمكنني حتى الآن البحث عن امتياز باسمه. لتحليله، اعرض طبقة الامتيازات على الخريطة وانقر على الامتياز لتحديده.",
        "hi": "मैं अभी किसी रियायत को उसके नाम से नहीं खोज सकता। इसका विश्लेषण करने के लिए, मानचित्र पर रियायतों की परत दिखाएं और उसे चुनने के लिए रियायत पर क्लिक करें।",
        "vi": "Tôi chưa thể tìm khu nhượng quyền theo tên. Để phân tích, hãy hiển thị lớp khu nhượng quyền trên bản đồ và nhấp vào khu nhượng quyền để chọn.",
        "sw": "Bado siwezi kutafuta makubaliano kwa jina lake. Ili kuyachambua, onyesha tabaka la makubaliano kwenye ramani na ubofye makubaliano hayo ili kuyachagua.",
        "tr": "Henüz bir imtiyaz alanını adıyla arayamıyorum. Analiz etmek için haritada imtiyaz alanları katmanını gösterin ve seçmek için imtiyaz alanına tıklayın.",
    },
    "pick_aoi.duplicate_names": {
        "en": "I found multiple locations named '{short_name}' in different countries. Please tell me which one you meant:\n\n{candidate_names}\n\nWhich location are you looking for?",
        "es": "Encontré varios lugares llamados '{short_name}' en diferentes países. Indíqueme cuál quiso decir:\n\n{candidate_names}\n\n¿Qué ubicación está buscando?",
        "fr": "J'ai trouvé plusieurs lieux nommés « {short_name} » dans différents pays. Merci de préciser lequel vous vouliez dire :\n\n{candidate_names}\n\nQuel emplacement recherchez-vous ?",
        "pt": "Encontrei vários locais chamados '{short_name}' em países diferentes. Diga-me qual deles você quis dizer:\n\n{candidate_names}\n\nQual local você está procurando?",
        "id": "Saya menemukan beberapa lokasi bernama '{short_name}' di negara yang berbeda. Beri tahu saya mana yang Anda maksud:\n\n{candidate_names}\n\nLokasi mana yang Anda cari?",
        "de": "Ich habe mehrere Orte namens '{short_name}' in verschiedenen Ländern gefunden. Bitte teilen Sie mir mit, welchen Sie meinten:\n\n{candidate_names}\n\nWelchen Ort suchen Sie?",
        "it": "Ho trovato più località chiamate '{short_name}' in paesi diversi. Indicami quale intendevi:\n\n{candidate_names}\n\nQuale località stai cercando?",
        "nl": "Ik heb meerdere locaties genaamd '{short_name}' in verschillende landen gevonden. Laat me weten welke u bedoelde:\n\n{candidate_names}\n\nWelke locatie zoekt u?",
        "ru": "Я нашёл несколько мест с названием '{short_name}' в разных странах. Пожалуйста, уточните, какое вы имели в виду:\n\n{candidate_names}\n\nКакое место вы ищете?",
        "zh": "我在不同国家找到了多个名为“{short_name}”的地点。请告诉我您指的是哪一个：\n\n{candidate_names}\n\n您要查找的是哪个地点？",
        "ar": "وجدت عدة مواقع تسمى '{short_name}' في بلدان مختلفة. يرجى إخباري بأيها تقصد:\n\n{candidate_names}\n\nأي موقع تبحث عنه؟",
        "hi": "मुझे अलग-अलग देशों में '{short_name}' नाम के कई स्थान मिले। कृपया मुझे बताएं कि आपका मतलब किससे था:\n\n{candidate_names}\n\nआप किस स्थान की खोज कर रहे हैं?",
        "vi": "Tôi tìm thấy nhiều địa điểm có tên '{short_name}' ở các quốc gia khác nhau. Vui lòng cho tôi biết bạn muốn nói đến địa điểm nào:\n\n{candidate_names}\n\nBạn đang tìm địa điểm nào?",
        "sw": "Nimepata maeneo kadhaa yenye jina '{short_name}' katika nchi tofauti. Tafadhali niambie ni lipi ulilomaanisha:\n\n{candidate_names}\n\nUnatafuta eneo lipi?",
        "tr": "Farklı ülkelerde '{short_name}' adında birden fazla yer buldum. Lütfen hangisini kastettiğinizi söyleyin:\n\n{candidate_names}\n\nHangi konumu arıyorsunuz?",
    },
    "pick_aoi.global_subregion_country_only": {
        "en": "Global queries only support subregion='country'. Please set subregion='country' to compare across all countries.",
        "es": "Las consultas globales solo admiten subregion='country'. Establezca subregion='country' para comparar entre todos los países.",
        "fr": "Les requêtes globales ne prennent en charge que subregion='country'. Définissez subregion='country' pour comparer tous les pays.",
        "pt": "As consultas globais só suportam subregion='country'. Defina subregion='country' para comparar entre todos os países.",
        "id": "Kueri global hanya mendukung subregion='country'. Setel subregion='country' untuk membandingkan seluruh negara.",
        "de": "Globale Anfragen unterstützen nur subregion='country'. Bitte setzen Sie subregion='country', um alle Länder zu vergleichen.",
        "it": "Le query globali supportano solo subregion='country'. Impostare subregion='country' per confrontare tutti i paesi.",
        "nl": "Globale query's ondersteunen alleen subregion='country'. Stel subregion='country' in om alle landen te vergelijken.",
        "ru": "Глобальные запросы поддерживают только subregion='country'. Установите subregion='country', чтобы сравнить все страны.",
        "zh": "全球查询仅支持 subregion='country'。请设置 subregion='country' 以比较所有国家。",
        "ar": "الاستعلامات العالمية تدعم فقط subregion='country'. يرجى ضبط subregion='country' للمقارنة بين جميع البلدان.",
        "hi": "वैश्विक क्वेरी केवल subregion='country' का समर्थन करती हैं। सभी देशों की तुलना करने के लिए कृपया subregion='country' सेट करें।",
        "vi": "Truy vấn toàn cầu chỉ hỗ trợ subregion='country'. Vui lòng đặt subregion='country' để so sánh giữa tất cả các quốc gia.",
        "sw": "Maswali ya kimataifa yanasaidia tu subregion='country'. Tafadhali weka subregion='country' ili kulinganisha nchi zote.",
        "tr": "Genel sorgular yalnızca subregion='country' değerini destekler. Tüm ülkeleri karşılaştırmak için lütfen subregion='country' olarak ayarlayın.",
    },
}

# On-the-fly translations of templates for languages outside MESSAGES, keyed
# by (message key, language code). Populated lazily by `t()`; lives for the
# process lifetime, same tradeoff as the retriever/model caches in
# src.agent.subagents.pick_dataset.tool.
_translation_cache: dict[tuple[str, str], str] = {}


# Deterministic chart titles and category labels. The agent path gets these
# in the conversation language from the model; these keys give the
# rule-based generators the same treatment.
MESSAGES.update(
    {
        "charts.tcl.annual_loss": {
            "en": "Annual Tree Cover Loss",
            "es": "Pérdida anual de cobertura arbórea",
            "fr": "Perte annuelle de couvert arboré",
            "pt": "Perda anual de cobertura arbórea",
            "id": "Kehilangan Tutupan Pohon Tahunan",
            "de": "Jährlicher Baumbestandsverlust",
            "it": "Perdita annuale di copertura arborea",
            "nl": "Jaarlijks verlies aan boomkroonbedekking",
            "ru": "Ежегодная потеря древесного покрова",
            "zh": "年度树木覆盖损失",
            "ar": "الفقدان السنوي للغطاء الشجري",
            "hi": "वार्षिक वृक्ष आवरण हानि",
            "vi": "Mất độ che phủ cây hằng năm",
            "sw": "Upotevu wa Mwaka wa Uoto wa Miti",
            "tr": "Yıllık Ağaç Örtüsü Kaybı",
        },
        "charts.tcl.annual_emissions": {
            "en": "Annual GHG Emissions from Tree Cover Loss",
            "es": "Emisiones anuales de GEI por pérdida de cobertura arbórea",
            "fr": "Émissions annuelles de GES dues à la perte de couvert arboré",
            "pt": "Emissões anuais de GEE pela perda de cobertura arbórea",
            "id": "Emisi GRK Tahunan dari Kehilangan Tutupan Pohon",
            "de": "Jährliche THG-Emissionen aus Baumbestandsverlust",
            "it": "Emissioni annuali di GHG da perdita di copertura arborea",
            "nl": "Jaarlijkse broeikasgasemissies door verlies aan boomkroonbedekking",
            "ru": "Ежегодные выбросы ПГ от потери древесного покрова",
            "zh": "树木覆盖损失的年度温室气体排放",
            "ar": "الانبعاثات السنوية لغازات الدفيئة من فقدان الغطاء الشجري",
            "hi": "वृक्ष आवरण हानि से वार्षिक जीएचजी उत्सर्जन",
            "vi": "Phát thải KNK hằng năm do mất độ che phủ cây",
            "sw": "Uzalishaji wa Mwaka wa Gesi Chafu kutokana na Upotevu wa Uoto wa Miti",
            "tr": "Ağaç Örtüsü Kaybından Yıllık Sera Gazı Emisyonları",
        },
        "charts.fire_alerts.by_confidence": {
            "en": "VIIRS Fire Alerts by Confidence",
            "es": "Alertas de incendios VIIRS por confianza",
            "fr": "Alertes incendies VIIRS par niveau de confiance",
            "pt": "Alertas de incêndio VIIRS por confiança",
            "id": "Peringatan Kebakaran VIIRS menurut Tingkat Keyakinan",
            "de": "VIIRS-Feuerwarnungen nach Konfidenz",
            "it": "Allerte incendi VIIRS per livello di confidenza",
            "nl": "VIIRS-brandwaarschuwingen naar betrouwbaarheid",
            "ru": "Оповещения о пожарах VIIRS по достоверности",
            "zh": "按置信度划分的 VIIRS 火灾预警",
            "ar": "تنبيهات حرائق VIIRS حسب مستوى الثقة",
            "hi": "विश्वास स्तर के अनुसार VIIRS आग अलर्ट",
            "vi": "Cảnh báo cháy VIIRS theo độ tin cậy",
            "sw": "Arifa za moto za VIIRS kwa kiwango cha uhakika",
            "tr": "Güvene göre VIIRS yangın uyarıları",
        },
        "charts.integrated_alerts.by_confidence": {
            "en": "Integrated Deforestation Alerts by Confidence",
            "es": "Alertas integradas de deforestación por confianza",
            "fr": "Alertes intégrées de déforestation par niveau de confiance",
            "pt": "Alertas integrados de desmatamento por confiança",
            "id": "Peringatan Deforestasi Terpadu menurut Tingkat Keyakinan",
            "de": "Integrierte Entwaldungswarnungen nach Konfidenz",
            "it": "Allerte integrate di deforestazione per livello di confidenza",
            "nl": "Geïntegreerde ontbossingswaarschuwingen naar betrouwbaarheid",
            "ru": "Интегрированные оповещения о вырубке по достоверности",
            "zh": "按置信度划分的综合毁林预警",
            "ar": "تنبيهات إزالة الغابات المتكاملة حسب مستوى الثقة",
            "hi": "विश्वास स्तर के अनुसार एकीकृत वनोन्मूलन अलर्ट",
            "vi": "Cảnh báo mất rừng tích hợp theo độ tin cậy",
            "sw": "Tahadhari Jumuishi za Ukataji Miti kwa Kiwango cha Uhakika",
            "tr": "Güven Düzeyine Göre Entegre Ormansızlaşma Uyarıları",
        },
        "charts.lgms.full_detail": {
            "en": "Net GHG Flux — Full Detail",
            "es": "Flujo neto de GEI — Detalle completo",
            "fr": "Flux net de GES — Détail complet",
            "pt": "Fluxo líquido de GEE — Detalhe completo",
            "id": "Fluks GRK Bersih — Rincian Lengkap",
            "de": "Netto-THG-Fluss — Vollständige Aufschlüsselung",
            "it": "Flusso netto di GHG — Dettaglio completo",
            "nl": "Netto broeikasgasflux — Volledig detail",
            "ru": "Чистый поток ПГ — полная детализация",
            "zh": "净温室气体通量 — 完整明细",
            "ar": "صافي تدفق غازات الدفيئة — التفاصيل الكاملة",
            "hi": "शुद्ध जीएचजी प्रवाह — पूर्ण विवरण",
            "vi": "Dòng KNK ròng — Chi tiết đầy đủ",
            "sw": "Mtiririko Halisi wa Gesi Chafu — Maelezo Kamili",
            "tr": "Net Sera Gazı Akışı — Tam Ayrıntı",
        },
        "charts.lgms.by_category": {
            "en": "Net GHG Flux by Category",
            "es": "Flujo neto de GEI por categoría",
            "fr": "Flux net de GES par catégorie",
            "pt": "Fluxo líquido de GEE por categoria",
            "id": "Fluks GRK Bersih menurut Kategori",
            "de": "Netto-THG-Fluss nach Kategorie",
            "it": "Flusso netto di GHG per categoria",
            "nl": "Netto broeikasgasflux per categorie",
            "ru": "Чистый поток ПГ по категориям",
            "zh": "按类别划分的净温室气体通量",
            "ar": "صافي تدفق غازات الدفيئة حسب الفئة",
            "hi": "श्रेणी के अनुसार शुद्ध जीएचजी प्रवाह",
            "vi": "Dòng KNK ròng theo danh mục",
            "sw": "Mtiririko Halisi wa Gesi Chafu kwa Kundi",
            "tr": "Kategoriye Göre Net Sera Gazı Akışı",
        },
        "charts.lgms.summary": {
            "en": "Net GHG Flux Summary",
            "es": "Resumen del flujo neto de GEI",
            "fr": "Résumé du flux net de GES",
            "pt": "Resumo do fluxo líquido de GEE",
            "id": "Ringkasan Fluks GRK Bersih",
            "de": "Zusammenfassung des Netto-THG-Flusses",
            "it": "Riepilogo del flusso netto di GHG",
            "nl": "Samenvatting netto broeikasgasflux",
            "ru": "Сводка чистого потока ПГ",
            "zh": "净温室气体通量摘要",
            "ar": "ملخص صافي تدفق غازات الدفيئة",
            "hi": "शुद्ध जीएचजी प्रवाह सारांश",
            "vi": "Tóm tắt dòng KNK ròng",
            "sw": "Muhtasari wa Mtiririko Halisi wa Gesi Chafu",
            "tr": "Net Sera Gazı Akışı Özeti",
        },
        "charts.lgms.annual_average": {
            "en": "Net GHG Flux — Annual Average",
            "es": "Flujo neto de GEI — Promedio anual",
            "fr": "Flux net de GES — Moyenne annuelle",
            "pt": "Fluxo líquido de GEE — Média anual",
            "id": "Fluks GRK Bersih — Rata-rata Tahunan",
            "de": "Netto-THG-Fluss — Jahresdurchschnitt",
            "it": "Flusso netto di GHG — Media annuale",
            "nl": "Netto broeikasgasflux — Jaargemiddelde",
            "ru": "Чистый поток ПГ — среднегодовой",
            "zh": "净温室气体通量 — 年平均",
            "ar": "صافي تدفق غازات الدفيئة — المتوسط السنوي",
            "hi": "शुद्ध जीएचजी प्रवाह — वार्षिक औसत",
            "vi": "Dòng KNK ròng — Trung bình hằng năm",
            "sw": "Mtiririko Halisi wa Gesi Chafu — Wastani wa Mwaka",
            "tr": "Net Sera Gazı Akışı — Yıllık Ortalama",
        },
        "charts.land_cover.composition": {
            "en": "Land Cover Composition",
            "es": "Composición de la cobertura terrestre",
            "fr": "Composition de la couverture terrestre",
            "pt": "Composição da cobertura do solo",
            "id": "Komposisi Tutupan Lahan",
            "de": "Zusammensetzung der Landbedeckung",
            "it": "Composizione della copertura del suolo",
            "nl": "Samenstelling van landbedekking",
            "ru": "Состав земного покрова",
            "zh": "土地覆盖构成",
            "ar": "تركيب الغطاء الأرضي",
            "hi": "भूमि आवरण संरचना",
            "vi": "Thành phần lớp phủ đất",
            "sw": "Muundo wa Uoto wa Ardhi",
            "tr": "Arazi Örtüsü Bileşimi",
        },
        "charts.land_cover.transitions": {
            "en": "Land Cover Transitions",
            "es": "Transiciones de cobertura terrestre",
            "fr": "Transitions de couverture terrestre",
            "pt": "Transições de cobertura do solo",
            "id": "Transisi Tutupan Lahan",
            "de": "Übergänge der Landbedeckung",
            "it": "Transizioni della copertura del suolo",
            "nl": "Overgangen in landbedekking",
            "ru": "Переходы земного покрова",
            "zh": "土地覆盖转变",
            "ar": "تحولات الغطاء الأرضي",
            "hi": "भूमि आवरण परिवर्तन",
            "vi": "Chuyển đổi lớp phủ đất",
            "sw": "Mabadiliko ya Uoto wa Ardhi",
            "tr": "Arazi Örtüsü Geçişleri",
        },
        "charts.natural_lands.by_class": {
            "en": "Natural Lands Area by Class",
            "es": "Superficie de tierras naturales por clase",
            "fr": "Superficie des terres naturelles par classe",
            "pt": "Área de terras naturais por classe",
            "id": "Luas Lahan Alami menurut Kelas",
            "de": "Fläche natürlicher Flächen nach Klasse",
            "it": "Superficie di terre naturali per classe",
            "nl": "Oppervlakte natuurlijke gebieden per klasse",
            "ru": "Площадь природных территорий по классам",
            "zh": "按类别划分的自然土地面积",
            "ar": "مساحة الأراضي الطبيعية حسب الفئة",
            "hi": "वर्ग के अनुसार प्राकृतिक भूमि क्षेत्र",
            "vi": "Diện tích đất tự nhiên theo lớp",
            "sw": "Eneo la Ardhi Asilia kwa Kundi",
            "tr": "Sınıfa Göre Doğal Alan Yüzölçümü",
        },
        "charts.grasslands.by_year": {
            "en": "Natural and Semi-Natural Grassland Extent by Year",
            "es": "Extensión de pastizales naturales y seminaturales por año",
            "fr": "Étendue des prairies naturelles et semi-naturelles par année",
            "pt": "Extensão de pastagens naturais e seminaturais por ano",
            "id": "Luas Padang Rumput Alami dan Semi-Alami per Tahun",
            "de": "Ausdehnung natürlicher und naturnaher Grasländer nach Jahr",
            "it": "Estensione delle praterie naturali e seminaturali per anno",
            "nl": "Omvang van natuurlijke en halfnatuurlijke graslanden per jaar",
            "ru": "Площадь естественных и полуестественных лугов по годам",
            "zh": "按年份划分的天然和半天然草地范围",
            "ar": "مساحة الأراضي العشبية الطبيعية وشبه الطبيعية حسب السنة",
            "hi": "वर्ष के अनुसार प्राकृतिक और अर्ध-प्राकृतिक घासभूमि विस्तार",
            "vi": "Diện tích đồng cỏ tự nhiên và bán tự nhiên theo năm",
            "sw": "Ukubwa wa Nyanda za Majani Asilia na Nusu-Asilia kwa Mwaka",
            "tr": "Yıllara Göre Doğal ve Yarı Doğal Otlak Alanı",
        },
        "charts.tree_cover_gain.by_period": {
            "en": "Tree Cover Gain by Period",
            "es": "Ganancia de cobertura arbórea por período",
            "fr": "Gain de couvert arboré par période",
            "pt": "Ganho de cobertura arbórea por período",
            "id": "Pertambahan Tutupan Pohon per Periode",
            "de": "Baumbestandszuwachs nach Zeitraum",
            "it": "Guadagno di copertura arborea per periodo",
            "nl": "Toename van boomkroonbedekking per periode",
            "ru": "Прирост древесного покрова по периодам",
            "zh": "按时期划分的树木覆盖增加",
            "ar": "زيادة الغطاء الشجري حسب الفترة",
            "hi": "अवधि के अनुसार वृक्ष आवरण वृद्धि",
            "vi": "Tăng độ che phủ cây theo giai đoạn",
            "sw": "Ongezeko la Uoto wa Miti kwa Kipindi",
            "tr": "Döneme Göre Ağaç Örtüsü Kazanımı",
        },
        "charts.forest_flux.net": {
            "en": "Forest Greenhouse Gas Net Flux",
            "es": "Flujo neto de gases de efecto invernadero forestales",
            "fr": "Flux net de gaz à effet de serre forestiers",
            "pt": "Fluxo líquido de gases de efeito estufa florestais",
            "id": "Fluks Bersih Gas Rumah Kaca Hutan",
            "de": "Netto-Treibhausgasfluss des Waldes",
            "it": "Flusso netto di gas serra forestali",
            "nl": "Netto broeikasgasflux van bossen",
            "ru": "Чистый поток парниковых газов леса",
            "zh": "森林温室气体净通量",
            "ar": "صافي تدفق غازات الدفيئة الحرجية",
            "hi": "वन ग्रीनहाउस गैस शुद्ध प्रवाह",
            "vi": "Dòng khí nhà kính ròng của rừng",
            "sw": "Mtiririko Halisi wa Gesi Chafu za Misitu",
            "tr": "Orman Sera Gazı Net Akışı",
        },
        "charts.tree_cover.extent": {
            "en": "Tree Cover Extent",
            "es": "Extensión de la cobertura arbórea",
            "fr": "Étendue du couvert arboré",
            "pt": "Extensão da cobertura arbórea",
            "id": "Luas Tutupan Pohon",
            "de": "Ausdehnung des Baumbestands",
            "it": "Estensione della copertura arborea",
            "nl": "Omvang van boomkroonbedekking",
            "ru": "Площадь древесного покрова",
            "zh": "树木覆盖范围",
            "ar": "مساحة الغطاء الشجري",
            "hi": "वृक्ष आवरण विस्तार",
            "vi": "Diện tích độ che phủ cây",
            "sw": "Ukubwa wa Uoto wa Miti",
            "tr": "Ağaç Örtüsü Alanı",
        },
        "charts.tcl_by_driver.by_driver": {
            "en": "Tree Cover Loss by Dominant Driver",
            "es": "Pérdida de cobertura arbórea por causa dominante",
            "fr": "Perte de couvert arboré par facteur dominant",
            "pt": "Perda de cobertura arbórea por fator dominante",
            "id": "Kehilangan Tutupan Pohon menurut Pemicu Dominan",
            "de": "Baumbestandsverlust nach dominanter Ursache",
            "it": "Perdita di copertura arborea per fattore dominante",
            "nl": "Verlies aan boomkroonbedekking naar dominante oorzaak",
            "ru": "Потеря древесного покрова по основной причине",
            "zh": "按主要驱动因素划分的树木覆盖损失",
            "ar": "فقدان الغطاء الشجري حسب المسبب الرئيسي",
            "hi": "प्रमुख कारक के अनुसार वृक्ष आवरण हानि",
            "vi": "Mất độ che phủ cây theo nguyên nhân chính",
            "sw": "Upotevu wa Uoto wa Miti kwa Kichocheo Kikuu",
            "tr": "Baskın Etkene Göre Ağaç Örtüsü Kaybı",
        },
        "charts.sluc.by_gas": {
            "en": "Deforestation Emissions by Gas Type (tCO2e)",
            "es": "Emisiones por deforestación según tipo de gas (tCO2e)",
            "fr": "Émissions liées à la déforestation par type de gaz (tCO2e)",
            "pt": "Emissões por desmatamento segundo tipo de gás (tCO2e)",
            "id": "Emisi Deforestasi menurut Jenis Gas (tCO2e)",
            "de": "Entwaldungsemissionen nach Gasart (tCO2e)",
            "it": "Emissioni da deforestazione per tipo di gas (tCO2e)",
            "nl": "Ontbossingsemissies per gassoort (tCO2e)",
            "ru": "Выбросы от обезлесения по типу газа (tCO2e)",
            "zh": "按气体类型划分的毁林排放 (tCO2e)",
            "ar": "انبعاثات إزالة الغابات حسب نوع الغاز (tCO2e)",
            "hi": "गैस प्रकार के अनुसार वनोन्मूलन उत्सर्जन (tCO2e)",
            "vi": "Phát thải do mất rừng theo loại khí (tCO2e)",
            "sw": "Uzalishaji wa Ukataji Miti kwa Aina ya Gesi (tCO2e)",
            "tr": "Gaz Türüne Göre Ormansızlaşma Emisyonları (tCO2e)",
        },
        "charts.sluc.by_crop": {
            "en": "Deforestation Emissions by Crop (tCO2e)",
            "es": "Emisiones por deforestación según cultivo (tCO2e)",
            "fr": "Émissions liées à la déforestation par culture (tCO2e)",
            "pt": "Emissões por desmatamento segundo cultura (tCO2e)",
            "id": "Emisi Deforestasi menurut Komoditas (tCO2e)",
            "de": "Entwaldungsemissionen nach Kulturpflanze (tCO2e)",
            "it": "Emissioni da deforestazione per coltura (tCO2e)",
            "nl": "Ontbossingsemissies per gewas (tCO2e)",
            "ru": "Выбросы от обезлесения по культурам (tCO2e)",
            "zh": "按作物划分的毁林排放 (tCO2e)",
            "ar": "انبعاثات إزالة الغابات حسب المحصول (tCO2e)",
            "hi": "फसल के अनुसार वनोन्मूलन उत्सर्जन (tCO2e)",
            "vi": "Phát thải do mất rừng theo cây trồng (tCO2e)",
            "sw": "Uzalishaji wa Ukataji Miti kwa Zao (tCO2e)",
            "tr": "Ürüne Göre Ormansızlaşma Emisyonları (tCO2e)",
        },
        "charts.tcl_by_fires.annual_split": {
            "en": "Annual Tree Cover Loss from Fires vs Other Causes",
            "es": "Pérdida anual de cobertura arbórea por incendios frente a otras causas",
            "fr": "Perte annuelle de couvert arboré due aux incendies et à d'autres causes",
            "pt": "Perda anual de cobertura arbórea por incêndios versus outras causas",
            "id": "Kehilangan Tutupan Pohon Tahunan akibat Kebakaran dibanding Penyebab Lain",
            "de": "Jährlicher Baumbestandsverlust durch Brände gegenüber anderen Ursachen",
            "it": "Perdita annuale di copertura arborea per incendi rispetto ad altre cause",
            "nl": "Jaarlijks verlies aan boomkroonbedekking door brand versus andere oorzaken",
            "ru": "Ежегодная потеря древесного покрова от пожаров и других причин",
            "zh": "火灾与其他原因导致的年度树木覆盖损失",
            "ar": "الفقدان السنوي للغطاء الشجري بسبب الحرائق مقابل الأسباب الأخرى",
            "hi": "आग बनाम अन्य कारणों से वार्षिक वृक्ष आवरण हानि",
            "vi": "Mất độ che phủ cây hằng năm do cháy so với nguyên nhân khác",
            "sw": "Upotevu wa Mwaka wa Uoto wa Miti kwa Moto dhidi ya Sababu Nyingine",
            "tr": "Yangınlara Karşı Diğer Nedenlere Göre Yıllık Ağaç Örtüsü Kaybı",
        },
        "charts.tcl_by_fires.split": {
            "en": "Tree Cover Loss from Fires vs Other Causes",
            "es": "Pérdida de cobertura arbórea por incendios frente a otras causas",
            "fr": "Perte de couvert arboré due aux incendies et à d'autres causes",
            "pt": "Perda de cobertura arbórea por incêndios versus outras causas",
            "id": "Kehilangan Tutupan Pohon akibat Kebakaran dibanding Penyebab Lain",
            "de": "Baumbestandsverlust durch Brände gegenüber anderen Ursachen",
            "it": "Perdita di copertura arborea per incendi rispetto ad altre cause",
            "nl": "Verlies aan boomkroonbedekking door brand versus andere oorzaken",
            "ru": "Потеря древесного покрова от пожаров и других причин",
            "zh": "火灾与其他原因导致的树木覆盖损失",
            "ar": "فقدان الغطاء الشجري بسبب الحرائق مقابل الأسباب الأخرى",
            "hi": "आग बनाम अन्य कारणों से वृक्ष आवरण हानि",
            "vi": "Mất độ che phủ cây do cháy so với nguyên nhân khác",
            "sw": "Upotevu wa Uoto wa Miti kwa Moto dhidi ya Sababu Nyingine",
            "tr": "Yangınlara Karşı Diğer Nedenlere Göre Ağaç Örtüsü Kaybı",
        },
        "charts.label.gross_emissions": {
            "en": "Gross emissions",
            "es": "Emisiones brutas",
            "fr": "Émissions brutes",
            "pt": "Emissões brutas",
            "id": "Emisi bruto",
            "de": "Bruttoemissionen",
            "it": "Emissioni lorde",
            "nl": "Bruto-uitstoot",
            "ru": "Валовые выбросы",
            "zh": "总排放量",
            "ar": "الانبعاثات الإجمالية",
            "hi": "सकल उत्सर्जन",
            "vi": "Phát thải gộp",
            "sw": "Uzalishaji jumla",
            "tr": "Brüt emisyonlar",
        },
        "charts.label.gross_removals": {
            "en": "Gross removals",
            "es": "Absorciones brutas",
            "fr": "Absorptions brutes",
            "pt": "Remoções brutas",
            "id": "Serapan bruto",
            "de": "Bruttoentnahmen",
            "it": "Assorbimenti lordi",
            "nl": "Bruto-opname",
            "ru": "Валовое поглощение",
            "zh": "总清除量",
            "ar": "الإزالات الإجمالية",
            "hi": "सकल अवशोषण",
            "vi": "Hấp thụ gộp",
            "sw": "Uondoaji jumla",
            "tr": "Brüt uzaklaştırmalar",
        },
        "charts.label.net_flux": {
            "en": "Net flux",
            "es": "Flujo neto",
            "fr": "Flux net",
            "pt": "Fluxo líquido",
            "id": "Fluks bersih",
            "de": "Nettofluss",
            "it": "Flusso netto",
            "nl": "Nettoflux",
            "ru": "Чистый поток",
            "zh": "净通量",
            "ar": "صافي التدفق",
            "hi": "शुद्ध प्रवाह",
            "vi": "Dòng ròng",
            "sw": "Mtiririko halisi",
            "tr": "Net akış",
        },
        "charts.label.fires": {
            "en": "Fires",
            "es": "Incendios",
            "fr": "Incendies",
            "pt": "Incêndios",
            "id": "Kebakaran",
            "de": "Brände",
            "it": "Incendi",
            "nl": "Branden",
            "ru": "Пожары",
            "zh": "火灾",
            "ar": "الحرائق",
            "hi": "आग",
            "vi": "Cháy",
            "sw": "Moto",
            "tr": "Yangınlar",
        },
        "charts.label.other": {
            "en": "Other",
            "es": "Otras causas",
            "fr": "Autres causes",
            "pt": "Outras causas",
            "id": "Lainnya",
            "de": "Andere Ursachen",
            "it": "Altre cause",
            "nl": "Overige oorzaken",
            "ru": "Прочие причины",
            "zh": "其他原因",
            "ar": "أسباب أخرى",
            "hi": "अन्य कारण",
            "vi": "Nguyên nhân khác",
            "sw": "Sababu nyingine",
            "tr": "Diğer nedenler",
        },
        "charts.tcl_natural_forest.annual_split": {
            "en": "Annual Tree Cover Loss in Natural Forest and Other Tree Cover",
            "es": "Pérdida anual de cobertura arbórea en bosque natural y otra cobertura arbórea",
            "fr": "Perte annuelle de couvert arboré en forêt naturelle et autre couvert arboré",
            "pt": "Perda anual de cobertura arbórea em floresta natural e outra cobertura arbórea",
            "id": "Kehilangan Tutupan Pohon Tahunan di Hutan Alam dan Tutupan Pohon Lainnya",
            "de": "Jährlicher Baumbestandsverlust in Naturwald und sonstigem Baumbestand",
            "it": "Perdita annuale di copertura arborea in foresta naturale e altra copertura arborea",
            "nl": "Jaarlijks verlies aan boomkroonbedekking in natuurlijk bos en overige boomkroonbedekking",
            "ru": "Ежегодная потеря древесного покрова в естественных лесах и прочем древесном покрове",
            "zh": "天然林与其他树木覆盖的年度树木覆盖损失",
            "ar": "الفقدان السنوي للغطاء الشجري في الغابات الطبيعية وغيرها من الغطاء الشجري",
            "hi": "प्राकृतिक वन और अन्य वृक्ष आवरण में वार्षिक वृक्ष आवरण हानि",
            "vi": "Mất độ che phủ cây hằng năm trong rừng tự nhiên và độ che phủ cây khác",
            "sw": "Upotevu wa Mwaka wa Uoto wa Miti katika Msitu wa Asili na Uoto Mwingine wa Miti",
            "tr": "Doğal Ormanda ve Diğer Ağaç Örtüsünde Yıllık Ağaç Örtüsü Kaybı",
        },
        "charts.label.natural_forest": {
            "en": "Natural forest",
            "es": "Bosque natural",
            "fr": "Forêt naturelle",
            "pt": "Floresta natural",
            "id": "Hutan alam",
            "de": "Naturwald",
            "it": "Foresta naturale",
            "nl": "Natuurlijk bos",
            "ru": "Естественный лес",
            "zh": "天然林",
            "ar": "غابة طبيعية",
            "hi": "प्राकृतिक वन",
            "vi": "Rừng tự nhiên",
            "sw": "Msitu wa asili",
            "tr": "Doğal orman",
        },
        "charts.label.other_tree_cover": {
            "en": "Other tree cover",
            "es": "Otra cobertura arbórea",
            "fr": "Autre couvert arboré",
            "pt": "Outra cobertura arbórea",
            "id": "Tutupan pohon lainnya",
            "de": "Sonstiger Baumbestand",
            "it": "Altra copertura arborea",
            "nl": "Overige boomkroonbedekking",
            "ru": "Прочий древесный покров",
            "zh": "其他树木覆盖",
            "ar": "غطاء شجري آخر",
            "hi": "अन्य वृक्ष आवरण",
            "vi": "Độ che phủ cây khác",
            "sw": "Uoto mwingine wa miti",
            "tr": "Diğer ağaç örtüsü",
        },
        "charts.label.low_confidence": {
            "en": "Low confidence",
            "es": "Confianza baja",
            "fr": "Confiance faible",
            "pt": "Confiança baixa",
            "id": "Keyakinan rendah",
            "de": "Niedrige Konfidenz",
            "it": "Confidenza bassa",
            "nl": "Lage betrouwbaarheid",
            "ru": "Низкая достоверность",
            "zh": "低置信度",
            "ar": "ثقة منخفضة",
            "hi": "कम विश्वास",
            "vi": "Độ tin cậy thấp",
            "sw": "Uhakika mdogo",
            "tr": "Düşük güven",
        },
        "charts.label.nominal_confidence": {
            "en": "Nominal confidence",
            "es": "Confianza nominal",
            "fr": "Confiance nominale",
            "pt": "Confiança nominal",
            "id": "Keyakinan nominal",
            "de": "Nominale Konfidenz",
            "it": "Confidenza nominale",
            "nl": "Nominale betrouwbaarheid",
            "ru": "Номинальная достоверность",
            "zh": "标称置信度",
            "ar": "ثقة اسمية",
            "hi": "सामान्य विश्वास",
            "vi": "Độ tin cậy danh nghĩa",
            "sw": "Uhakika wa kawaida",
            "tr": "Nominal güven",
        },
        "charts.label.high_confidence": {
            "en": "High confidence",
            "es": "Confianza alta",
            "fr": "Confiance élevée",
            "pt": "Confiança alta",
            "id": "Keyakinan tinggi",
            "de": "Hohe Konfidenz",
            "it": "Confidenza alta",
            "nl": "Hoge betrouwbaarheid",
            "ru": "Высокая достоверность",
            "zh": "高置信度",
            "ar": "ثقة عالية",
            "hi": "उच्च विश्वास",
            "vi": "Độ tin cậy cao",
            "sw": "Uhakika mkubwa",
            "tr": "Yüksek güven",
        },
        "charts.label.highest_confidence": {
            "en": "Highest confidence",
            "es": "Confianza máxima",
            "fr": "Confiance maximale",
            "pt": "Confiança máxima",
            "id": "Keyakinan tertinggi",
            "de": "Höchste Konfidenz",
            "it": "Confidenza massima",
            "nl": "Hoogste betrouwbaarheid",
            "ru": "Наивысшая достоверность",
            "zh": "最高置信度",
            "ar": "أعلى ثقة",
            "hi": "सर्वोच्च विश्वास",
            "vi": "Độ tin cậy cao nhất",
            "sw": "Uhakika mkubwa zaidi",
            "tr": "En yüksek güven",
        },
    }
)


# Analysis templates: the name in the template list and the section text
# used when the text model fails (src.api.services.analysis_templates).
MESSAGES.update(
    {
        "analysis_template.nrt_monitoring.label": {
            "en": "Near-real-time monitoring",
            "es": "Monitoreo casi en tiempo real",
            "fr": "Suivi en temps quasi réel",
            "pt": "Monitoramento quase em tempo real",
            "id": "Pemantauan hampir waktu nyata",
            "de": "Überwachung nahezu in Echtzeit",
            "it": "Monitoraggio quasi in tempo reale",
            "nl": "Bijna-realtime monitoring",
            "ru": "Мониторинг почти в реальном времени",
            "zh": "近实时监测",
            "ar": "رصد شبه فوري",
            "hi": "लगभग वास्तविक समय निगरानी",
            "vi": "Giám sát gần thời gian thực",
            "sw": "Ufuatiliaji wa karibu wakati halisi",
            "tr": "Neredeyse gerçek zamanlı izleme",
        },
        "analysis_template.nrt_monitoring.title": {
            "en": "Recent disturbance alerts in {aoi_name}",
            "es": "Alertas de perturbación recientes en {aoi_name}",
            "fr": "Alertes de perturbation récentes à {aoi_name}",
            "pt": "Alertas de perturbação recentes em {aoi_name}",
            "id": "Peringatan gangguan terbaru di {aoi_name}",
            "de": "Aktuelle Störungswarnungen in {aoi_name}",
            "it": "Allerte di disturbo recenti a {aoi_name}",
            "nl": "Recente verstoringswaarschuwingen in {aoi_name}",
            "ru": "Недавние оповещения о нарушениях: {aoi_name}",
            "zh": "{aoi_name}近期干扰预警",
            "ar": "تنبيهات الاضطراب الأخيرة في {aoi_name}",
            "hi": "{aoi_name} में हाल के विक्षोभ अलर्ट",
            "vi": "Cảnh báo xáo trộn gần đây tại {aoi_name}",
            "sw": "Tahadhari za hivi karibuni za usumbufu katika {aoi_name}",
            "tr": "{aoi_name} için son bozulma uyarıları",
        },
        "analysis_template.nrt_monitoring.description": {
            "en": (
                "Integrated disturbance alerts in {aoi_name} from "
                "{start_date} to {end_date}, with the alerts layer and "
                "satellite imagery. Alerts show possible disturbance, not "
                "confirmed deforestation."
            ),
            "es": (
                "Alertas integradas de perturbación en {aoi_name} del "
                "{start_date} al {end_date}, con la capa de alertas y "
                "las imágenes satelitales. Las alertas indican una posible "
                "perturbación, no deforestación confirmada."
            ),
            "fr": (
                "Alertes intégrées de perturbation à {aoi_name} du "
                "{start_date} au {end_date}, avec la couche des alertes et "
                "l'imagerie satellite. Les alertes indiquent une "
                "perturbation possible, pas une déforestation confirmée."
            ),
            "pt": (
                "Alertas integrados de perturbação em {aoi_name} de "
                "{start_date} a {end_date}, com a camada de alertas e "
                "imagens de satélite. Os alertas indicam uma possível "
                "perturbação, não desmatamento confirmado."
            ),
            "id": (
                "Peringatan gangguan terpadu di {aoi_name} dari "
                "{start_date} hingga {end_date}, dengan lapisan peringatan "
                "dan citra satelit. Peringatan menunjukkan kemungkinan "
                "gangguan, bukan deforestasi yang terkonfirmasi."
            ),
            "de": (
                "Integrierte Störungswarnungen in {aoi_name} vom "
                "{start_date} bis {end_date}, mit der Warnungsebene und "
                "Satellitenbildern. Die Warnungen zeigen mögliche "
                "Störungen, keine bestätigte Entwaldung."
            ),
            "it": (
                "Allerte integrate di disturbo a {aoi_name} dal "
                "{start_date} al {end_date}, con il livello delle allerte e "
                "le immagini satellitari. Le allerte indicano un possibile "
                "disturbo, non una deforestazione confermata."
            ),
            "nl": (
                "Geïntegreerde verstoringswaarschuwingen in {aoi_name} van "
                "{start_date} tot {end_date}, met de waarschuwingslaag en "
                "satellietbeelden. Waarschuwingen tonen mogelijke "
                "verstoring, geen bevestigde ontbossing."
            ),
            "ru": (
                "Интегрированные оповещения о нарушениях: {aoi_name}, с "
                "{start_date} по {end_date}, со слоем оповещений и "
                "спутниковыми снимками. Оповещения указывают на возможное "
                "нарушение, а не на подтверждённую вырубку."
            ),
            "zh": (
                "{aoi_name}从{start_date}到{end_date}的综合干扰预警，"
                "附预警图层和卫星影像。预警表示可能的干扰，"
                "而非已确认的毁林。"
            ),
            "ar": (
                "تنبيهات الاضطراب المتكاملة في {aoi_name} من {start_date} "
                "إلى {end_date}، مع طبقة التنبيهات وصور الأقمار الصناعية. "
                "تشير التنبيهات إلى اضطراب محتمل، وليس إلى إزالة غابات "
                "مؤكدة."
            ),
            "hi": (
                "{aoi_name} में {start_date} से {end_date} तक के एकीकृत "
                "विक्षोभ अलर्ट, अलर्ट परत और उपग्रह चित्रों के साथ। अलर्ट "
                "संभावित विक्षोभ दिखाते हैं, पुष्ट वनोन्मूलन नहीं।"
            ),
            "vi": (
                "Cảnh báo xáo trộn tích hợp tại {aoi_name} từ {start_date} "
                "đến {end_date}, kèm lớp cảnh báo và ảnh vệ tinh. Cảnh báo "
                "cho thấy xáo trộn có thể xảy ra, không phải mất rừng đã "
                "được xác nhận."
            ),
            "sw": (
                "Tahadhari jumuishi za usumbufu katika {aoi_name} kuanzia "
                "{start_date} hadi {end_date}, pamoja na tabaka la "
                "tahadhari na picha za setilaiti. Tahadhari zinaonyesha "
                "usumbufu unaowezekana, si ukataji miti uliothibitishwa."
            ),
            "tr": (
                "{aoi_name} için {start_date} ile {end_date} arasındaki "
                "entegre bozulma uyarıları, uyarı katmanı ve uydu "
                "görüntüleriyle birlikte. Uyarılar olası bozulmayı "
                "gösterir, doğrulanmış ormansızlaşmayı değil."
            ),
        },
        # Facts of the natural forest loss widget. The builder formats the
        # numbers; {share} carries its own percent sign.
        "analysis_template.natural_forest_loss.share": {
            "en": "From {start_year} to {end_year}, {share} of the tree cover loss in {aoi_name} was in natural forest: {natural_ha} ha of {total_ha} ha.",
            "es": "De {start_year} a {end_year}, el {share} de la pérdida de cobertura arbórea en {aoi_name} se produjo en bosque natural: {natural_ha} ha de {total_ha} ha.",
            "fr": "De {start_year} à {end_year}, {share} de la perte de couvert arboré à {aoi_name} a eu lieu en forêt naturelle : {natural_ha} ha sur {total_ha} ha.",
            "pt": "De {start_year} a {end_year}, {share} da perda de cobertura arbórea em {aoi_name} ocorreu em floresta natural: {natural_ha} ha de {total_ha} ha.",
            "id": "Dari {start_year} hingga {end_year}, {share} kehilangan tutupan pohon di {aoi_name} terjadi di hutan alam: {natural_ha} ha dari {total_ha} ha.",
            "de": "Von {start_year} bis {end_year} entfielen {share} des Baumbestandsverlusts in {aoi_name} auf Naturwald: {natural_ha} ha von {total_ha} ha.",
            "it": "Dal {start_year} al {end_year}, il {share} della perdita di copertura arborea a {aoi_name} è avvenuto in foresta naturale: {natural_ha} ha su {total_ha} ha.",
            "nl": "Van {start_year} tot {end_year} vond {share} van het verlies aan boomkroonbedekking in {aoi_name} plaats in natuurlijk bos: {natural_ha} ha van {total_ha} ha.",
            "ru": "С {start_year} по {end_year} год {share} потерь древесного покрова в {aoi_name} пришлось на естественные леса: {natural_ha} га из {total_ha} га.",
            "zh": "{start_year}年至{end_year}年，{aoi_name}的树木覆盖损失中有{share}发生在天然林：{total_ha}公顷中的{natural_ha}公顷。",
            "ar": "من {start_year} إلى {end_year}، وقع {share} من فقدان الغطاء الشجري في {aoi_name} في الغابات الطبيعية: {natural_ha} هكتار من أصل {total_ha} هكتار.",
            "hi": "{start_year} से {end_year} तक, {aoi_name} में वृक्ष आवरण हानि का {share} प्राकृतिक वन में हुआ: {total_ha} हेक्टेयर में से {natural_ha} हेक्टेयर।",
            "vi": "Từ {start_year} đến {end_year}, {share} diện tích mất độ che phủ cây tại {aoi_name} nằm trong rừng tự nhiên: {natural_ha} ha trên tổng số {total_ha} ha.",
            "sw": "Kuanzia {start_year} hadi {end_year}, {share} ya upotevu wa uoto wa miti katika {aoi_name} ulitokea katika msitu wa asili: hekta {natural_ha} kati ya hekta {total_ha}.",
            "tr": "{start_year}-{end_year} döneminde {aoi_name} bölgesindeki ağaç örtüsü kaybının {share} kadarı doğal ormanda gerçekleşti: {total_ha} ha alanın {natural_ha} ha kadarı.",
        },
        "analysis_template.natural_forest_loss.no_loss": {
            "en": "No tree cover loss was recorded in {aoi_name} from {start_year} to {end_year}.",
            "es": "No se registró pérdida de cobertura arbórea en {aoi_name} de {start_year} a {end_year}.",
            "fr": "Aucune perte de couvert arboré n'a été enregistrée à {aoi_name} de {start_year} à {end_year}.",
            "pt": "Nenhuma perda de cobertura arbórea foi registrada em {aoi_name} de {start_year} a {end_year}.",
            "id": "Tidak ada kehilangan tutupan pohon yang tercatat di {aoi_name} dari {start_year} hingga {end_year}.",
            "de": "Von {start_year} bis {end_year} wurde in {aoi_name} kein Baumbestandsverlust verzeichnet.",
            "it": "Dal {start_year} al {end_year} non è stata registrata alcuna perdita di copertura arborea a {aoi_name}.",
            "nl": "Van {start_year} tot {end_year} is in {aoi_name} geen verlies aan boomkroonbedekking geregistreerd.",
            "ru": "С {start_year} по {end_year} год потерь древесного покрова в {aoi_name} не зарегистрировано.",
            "zh": "{start_year}年至{end_year}年，{aoi_name}未记录到树木覆盖损失。",
            "ar": "لم يُسجَّل أي فقدان للغطاء الشجري في {aoi_name} من {start_year} إلى {end_year}.",
            "hi": "{start_year} से {end_year} तक {aoi_name} में कोई वृक्ष आवरण हानि दर्ज नहीं की गई।",
            "vi": "Không ghi nhận mất độ che phủ cây nào tại {aoi_name} từ {start_year} đến {end_year}.",
            "sw": "Hakuna upotevu wa uoto wa miti uliorekodiwa katika {aoi_name} kuanzia {start_year} hadi {end_year}.",
            "tr": "{start_year}-{end_year} döneminde {aoi_name} bölgesinde ağaç örtüsü kaybı kaydedilmedi.",
        },
        # Facts of the alerts widget: the 7 days to the latest alert date, or
        # the part of them the period covers. The builder formats {area_ha}.
        "analysis_template.alerts.week": {
            "en": "From {start_date} to {end_date}, {aoi_name} had {days} alert day(s) with {area_ha} ha of high and highest confidence integrated alerts.",
            "es": "Del {start_date} al {end_date}, {aoi_name} tuvo {days} día(s) con alertas, con {area_ha} ha de alertas integradas de confianza alta y máxima.",
            "fr": "Du {start_date} au {end_date}, {aoi_name} a compté {days} jour(s) d'alerte, avec {area_ha} ha d'alertes intégrées de confiance élevée et maximale.",
            "pt": "De {start_date} a {end_date}, {aoi_name} teve {days} dia(s) com alertas, com {area_ha} ha de alertas integrados de confiança alta e máxima.",
            "id": "Dari {start_date} hingga {end_date}, {aoi_name} memiliki {days} hari peringatan dengan {area_ha} ha peringatan terintegrasi berkeyakinan tinggi dan tertinggi.",
            "de": "Vom {start_date} bis {end_date} gab es in {aoi_name} an {days} Tag(en) Warnungen, mit {area_ha} ha integrierter Warnungen hoher und höchster Konfidenz.",
            "it": "Dal {start_date} al {end_date}, {aoi_name} ha avuto {days} giorno/i di allerta, con {area_ha} ha di allerte integrate ad affidabilità alta e massima.",
            "nl": "Van {start_date} tot {end_date} had {aoi_name} {days} waarschuwingsdag(en), met {area_ha} ha geïntegreerde waarschuwingen met hoge en hoogste betrouwbaarheid.",
            "ru": "С {start_date} по {end_date} в {aoi_name} было дней с оповещениями: {days}; площадь интегрированных оповещений высокой и наивысшей достоверности — {area_ha} га.",
            "zh": "{start_date}至{end_date}，{aoi_name}有{days}个预警日，高和最高置信度的综合预警面积为{area_ha}公顷。",
            "ar": "من {start_date} إلى {end_date}، سُجّلت في {aoi_name} تنبيهات في {days} يوم/أيام، بمساحة {area_ha} هكتار من التنبيهات المتكاملة ذات الثقة العالية والأعلى.",
            "hi": "{start_date} से {end_date} तक, {aoi_name} में {days} दिन अलर्ट रहे, जिनमें उच्च और उच्चतम विश्वसनीयता वाले एकीकृत अलर्ट का क्षेत्र {area_ha} हेक्टेयर था।",
            "vi": "Từ {start_date} đến {end_date}, {aoi_name} có {days} ngày có cảnh báo, với {area_ha} ha cảnh báo tích hợp có độ tin cậy cao và cao nhất.",
            "sw": "Kuanzia {start_date} hadi {end_date}, {aoi_name} ilikuwa na siku {days} za tahadhari, zenye hekta {area_ha} za tahadhari zilizounganishwa za uhakika wa juu na wa juu kabisa.",
            "tr": "{start_date} ile {end_date} arasında {aoi_name} bölgesinde {days} uyarı günü oldu; yüksek ve en yüksek güvenilirlikli entegre uyarıların alanı {area_ha} ha idi.",
        },
        "analysis_template.alerts.no_alerts": {
            "en": "No high or highest confidence integrated alerts were recorded in {aoi_name} from {start_date} to {end_date}.",
            "es": "No se registraron alertas integradas de confianza alta o máxima en {aoi_name} del {start_date} al {end_date}.",
            "fr": "Aucune alerte intégrée de confiance élevée ou maximale n'a été enregistrée à {aoi_name} du {start_date} au {end_date}.",
            "pt": "Nenhum alerta integrado de confiança alta ou máxima foi registrado em {aoi_name} de {start_date} a {end_date}.",
            "id": "Tidak ada peringatan terintegrasi berkeyakinan tinggi atau tertinggi yang tercatat di {aoi_name} dari {start_date} hingga {end_date}.",
            "de": "Vom {start_date} bis {end_date} wurden in {aoi_name} keine integrierten Warnungen hoher oder höchster Konfidenz verzeichnet.",
            "it": "Dal {start_date} al {end_date} non sono state registrate allerte integrate ad affidabilità alta o massima a {aoi_name}.",
            "nl": "Van {start_date} tot {end_date} zijn in {aoi_name} geen geïntegreerde waarschuwingen met hoge of hoogste betrouwbaarheid geregistreerd.",
            "ru": "С {start_date} по {end_date} в {aoi_name} не зарегистрировано интегрированных оповещений высокой или наивысшей достоверности.",
            "zh": "{start_date}至{end_date}，{aoi_name}未记录到高或最高置信度的综合预警。",
            "ar": "لم تُسجَّل أي تنبيهات متكاملة ذات ثقة عالية أو أعلى في {aoi_name} من {start_date} إلى {end_date}.",
            "hi": "{start_date} से {end_date} तक {aoi_name} में उच्च या उच्चतम विश्वसनीयता वाला कोई एकीकृत अलर्ट दर्ज नहीं किया गया।",
            "vi": "Không ghi nhận cảnh báo tích hợp nào có độ tin cậy cao hoặc cao nhất tại {aoi_name} từ {start_date} đến {end_date}.",
            "sw": "Hakuna tahadhari zilizounganishwa za uhakika wa juu au wa juu kabisa zilizorekodiwa katika {aoi_name} kuanzia {start_date} hadi {end_date}.",
            "tr": "{start_date} ile {end_date} arasında {aoi_name} bölgesinde yüksek veya en yüksek güvenilirlikli entegre uyarı kaydedilmedi.",
        },
        "analysis_template.fires_nrt_monitoring.label": {
            "en": "Fires near-real-time monitoring",
            "es": "Monitoreo de incendios casi en tiempo real",
            "fr": "Suivi des incendies en temps quasi réel",
            "pt": "Monitoramento de incêndios quase em tempo real",
            "id": "Pemantauan kebakaran hampir waktu nyata",
            "de": "Brandüberwachung nahezu in Echtzeit",
            "it": "Monitoraggio degli incendi quasi in tempo reale",
            "nl": "Bijna-realtime brandmonitoring",
            "ru": "Мониторинг пожаров почти в реальном времени",
            "zh": "火灾近实时监测",
            "ar": "رصد الحرائق شبه الفوري",
            "hi": "आग की लगभग वास्तविक समय निगरानी",
            "vi": "Giám sát cháy gần thời gian thực",
            "sw": "Ufuatiliaji wa moto wa karibu wakati halisi",
            "tr": "Neredeyse gerçek zamanlı yangın izleme",
        },
        "analysis_template.fires_nrt_monitoring.title": {
            "en": "Recent fire alerts in {aoi_name}",
            "es": "Alertas de incendios recientes en {aoi_name}",
            "fr": "Alertes incendies récentes à {aoi_name}",
            "pt": "Alertas de incêndio recentes em {aoi_name}",
            "id": "Peringatan kebakaran terbaru di {aoi_name}",
            "de": "Aktuelle Feuerwarnungen in {aoi_name}",
            "it": "Allerte incendi recenti a {aoi_name}",
            "nl": "Recente brandwaarschuwingen in {aoi_name}",
            "ru": "Недавние оповещения о пожарах: {aoi_name}",
            "zh": "{aoi_name}近期火灾预警",
            "ar": "تنبيهات الحرائق الأخيرة في {aoi_name}",
            "hi": "{aoi_name} में हाल के आग अलर्ट",
            "vi": "Cảnh báo cháy gần đây tại {aoi_name}",
            "sw": "Arifa za hivi karibuni za moto katika {aoi_name}",
            "tr": "{aoi_name} için son yangın uyarıları",
        },
        "analysis_template.fires_nrt_monitoring.description": {
            "en": "VIIRS fire alert detections from {start_date} to {end_date}, with the fire alerts layer and satellite imagery. Each detection is a heat anomaly seen by the satellite sensor, and low confidence detections can be false.",
            "es": "Detecciones de alertas de incendios VIIRS del {start_date} al {end_date}, con la capa de alertas de incendios y las imágenes satelitales. Cada detección es una anomalía térmica vista por el sensor satelital, y las detecciones de confianza baja pueden ser falsas.",
            "fr": "Détections d'alertes incendies VIIRS du {start_date} au {end_date}, avec la couche des alertes incendies et l'imagerie satellite. Chaque détection est une anomalie thermique vue par le capteur satellite, et les détections de confiance faible peuvent être fausses.",
            "pt": "Detecções de alertas de incêndio VIIRS de {start_date} a {end_date}, com a camada de alertas de incêndio e as imagens de satélite. Cada detecção é uma anomalia térmica vista pelo sensor do satélite, e detecções de confiança baixa podem ser falsas.",
            "id": "Deteksi peringatan kebakaran VIIRS dari {start_date} hingga {end_date}, dengan lapisan peringatan kebakaran dan citra satelit. Setiap deteksi adalah anomali panas yang terlihat oleh sensor satelit, dan deteksi berkeyakinan rendah bisa keliru.",
            "de": "VIIRS-Feuerwarnungen (Detektionen) vom {start_date} bis {end_date}, mit der Feuerwarnungsebene und Satellitenbildern. Jede Detektion ist eine vom Satellitensensor erfasste Wärmeanomalie; Detektionen niedriger Konfidenz können falsch sein.",
            "it": "Rilevamenti di allerte incendi VIIRS dal {start_date} al {end_date}, con il livello delle allerte incendi e le immagini satellitari. Ogni rilevamento è un'anomalia termica vista dal sensore satellitare, e i rilevamenti a confidenza bassa possono essere falsi.",
            "nl": "VIIRS-brandwaarschuwingen (detecties) van {start_date} tot {end_date}, met de laag met brandwaarschuwingen en satellietbeelden. Elke detectie is een warmteafwijking die de satellietsensor zag; detecties met lage betrouwbaarheid kunnen onjuist zijn.",
            "ru": "Обнаружения оповещений о пожарах VIIRS с {start_date} по {end_date}, со слоем оповещений о пожарах и спутниковыми снимками. Каждое обнаружение — тепловая аномалия, замеченная спутниковым датчиком; обнаружения низкой достоверности могут быть ложными.",
            "zh": "{start_date}至{end_date}的 VIIRS 火灾预警探测，附火灾预警图层和卫星影像。每次探测都是卫星传感器观测到的热异常，低置信度探测可能有误。",
            "ar": "رصد تنبيهات حرائق VIIRS من {start_date} إلى {end_date}، مع طبقة تنبيهات الحرائق وصور الأقمار الصناعية. كل رصد هو شذوذ حراري التقطه مستشعر القمر الصناعي، وقد يكون الرصد منخفض الثقة خاطئًا.",
            "hi": "{start_date} से {end_date} तक VIIRS आग अलर्ट की पहचान, आग अलर्ट परत और उपग्रह चित्रों के साथ। हर पहचान उपग्रह सेंसर द्वारा देखी गई ताप विसंगति है, और कम विश्वास वाली पहचान गलत हो सकती है।",
            "vi": "Các phát hiện cảnh báo cháy VIIRS từ {start_date} đến {end_date}, kèm lớp cảnh báo cháy và ảnh vệ tinh. Mỗi phát hiện là một dị thường nhiệt do cảm biến vệ tinh ghi nhận, và các phát hiện có độ tin cậy thấp có thể sai.",
            "sw": "Ugunduzi wa arifa za moto za VIIRS kuanzia {start_date} hadi {end_date}, pamoja na tabaka la arifa za moto na picha za setilaiti. Kila ugunduzi ni hitilafu ya joto iliyoonwa na kihisi cha setilaiti, na ugunduzi wa uhakika mdogo unaweza kuwa si sahihi.",
            "tr": "{start_date} ile {end_date} arasındaki VIIRS yangın uyarısı tespitleri, yangın uyarıları katmanı ve uydu görüntüleriyle. Her tespit, uydu sensörünün gördüğü bir ısı anomalisidir; düşük güvenilirlikli tespitler yanlış olabilir.",
        },
        # Facts of the fire alerts widget: the detections of the period. The
        # description does not name the area, so neither do they.
        "analysis_template.fire_alerts.period": {
            "en": "From {start_date} to {end_date}, there were {count} fire alert detections on {days} day(s).",
            "es": "Del {start_date} al {end_date}, hubo {count} detecciones de alertas de incendios en {days} día(s).",
            "fr": "Du {start_date} au {end_date}, il y a eu {count} détections d'alertes incendies sur {days} jour(s).",
            "pt": "De {start_date} a {end_date}, houve {count} detecções de alertas de incêndio em {days} dia(s).",
            "id": "Dari {start_date} hingga {end_date}, terdapat {count} deteksi peringatan kebakaran pada {days} hari.",
            "de": "Vom {start_date} bis {end_date} gab es {count} Feuerwarnungs-Detektionen an {days} Tag(en).",
            "it": "Dal {start_date} al {end_date} ci sono stati {count} rilevamenti di allerte incendi in {days} giorno/i.",
            "nl": "Van {start_date} tot {end_date} waren er {count} detecties van brandwaarschuwingen op {days} dag(en).",
            "ru": "С {start_date} по {end_date} было {count} обнаружений оповещений о пожарах; дней с обнаружениями: {days}.",
            "zh": "{start_date}至{end_date}，共有{count}次火灾预警探测，分布在{days}天。",
            "ar": "من {start_date} إلى {end_date}، كان هناك {count} رصد لتنبيهات الحرائق في {days} يوم/أيام.",
            "hi": "{start_date} से {end_date} तक, {days} दिनों में आग अलर्ट की {count} पहचान हुईं।",
            "vi": "Từ {start_date} đến {end_date}, có {count} phát hiện cảnh báo cháy trong {days} ngày.",
            "sw": "Kuanzia {start_date} hadi {end_date}, kulikuwa na ugunduzi {count} wa arifa za moto katika siku {days}.",
            "tr": "{start_date} ile {end_date} arasında {days} günde {count} yangın uyarısı tespiti oldu.",
        },
        "analysis_template.fire_alerts.none": {
            "en": "No fire alerts were detected from {start_date} to {end_date}.",
            "es": "No se detectaron alertas de incendios del {start_date} al {end_date}.",
            "fr": "Aucune alerte incendie n'a été détectée du {start_date} au {end_date}.",
            "pt": "Nenhum alerta de incêndio foi detectado de {start_date} a {end_date}.",
            "id": "Tidak ada peringatan kebakaran yang terdeteksi dari {start_date} hingga {end_date}.",
            "de": "Vom {start_date} bis {end_date} wurden keine Feuerwarnungen erkannt.",
            "it": "Dal {start_date} al {end_date} non sono state rilevate allerte incendi.",
            "nl": "Van {start_date} tot {end_date} zijn geen brandwaarschuwingen gedetecteerd.",
            "ru": "С {start_date} по {end_date} оповещений о пожарах не обнаружено.",
            "zh": "{start_date}至{end_date}未探测到火灾预警。",
            "ar": "لم تُرصد أي تنبيهات حرائق من {start_date} إلى {end_date}.",
            "hi": "{start_date} से {end_date} तक कोई आग अलर्ट नहीं मिला।",
            "vi": "Không phát hiện cảnh báo cháy nào từ {start_date} đến {end_date}.",
            "sw": "Hakuna arifa za moto zilizogunduliwa kuanzia {start_date} hadi {end_date}.",
            "tr": "{start_date} ile {end_date} arasında yangın uyarısı tespit edilmedi.",
        },
        "analysis_template.post_2020_forest_loss.label": {
            "en": "Post-2020 forest loss",
            "es": "Pérdida forestal posterior a 2020",
            "fr": "Perte forestière après 2020",
            "pt": "Perda florestal pós-2020",
            "id": "Kehilangan hutan pasca-2020",
            "de": "Waldverlust nach 2020",
            "it": "Perdita forestale dopo il 2020",
            "nl": "Bosverlies na 2020",
            "ru": "Потеря лесов после 2020 года",
            "zh": "2020年后的森林损失",
            "ar": "فقدان الغابات بعد عام 2020",
            "hi": "2020 के बाद वन हानि",
            "vi": "Mất rừng sau năm 2020",
            "sw": "Upotevu wa misitu baada ya 2020",
            "tr": "2020 sonrası orman kaybı",
        },
        "analysis_template.post_2020_forest_loss.title": {
            "en": "Post-2020 forest loss in {aoi_name}",
            "es": "Pérdida forestal posterior a 2020 en {aoi_name}",
            "fr": "Perte forestière après 2020 à {aoi_name}",
            "pt": "Perda florestal pós-2020 em {aoi_name}",
            "id": "Kehilangan hutan pasca-2020 di {aoi_name}",
            "de": "Waldverlust nach 2020 in {aoi_name}",
            "it": "Perdita forestale dopo il 2020 a {aoi_name}",
            "nl": "Bosverlies na 2020 in {aoi_name}",
            "ru": "Потеря лесов после 2020 года: {aoi_name}",
            "zh": "{aoi_name}2020年后的森林损失",
            "ar": "فقدان الغابات بعد عام 2020 في {aoi_name}",
            "hi": "{aoi_name} में 2020 के बाद वन हानि",
            "vi": "Mất rừng sau năm 2020 tại {aoi_name}",
            "sw": "Upotevu wa misitu baada ya 2020 katika {aoi_name}",
            "tr": "{aoi_name} için 2020 sonrası orman kaybı",
        },
        # Follows the natural forest fact (the share or "no loss").
        "analysis_template.post_2020_forest_loss.description": {
            "en": (
                "The SBTN Natural Lands Map is a 2020 baseline, so the "
                "split covers loss from 2021 on. A 10% canopy density "
                "threshold applies, lower than Global Forest Watch's default "
                "of 30%, so the totals are higher than its default figures. "
                "Other tree cover is "
                "non-natural forest, such as plantations and tree crops, "
                "plus loss outside the 2020 forest classes. Natural forest "
                "is broader than primary forest: it includes regenerated "
                "and secondary natural forest and excludes plantations. "
                "Tree cover loss is not the same as deforestation."
            ),
            "es": (
                "El Mapa de Tierras Naturales de SBTN es una línea de base "
                "de 2020, por lo que la división cubre la pérdida desde "
                "2021. Se aplica un umbral de densidad del dosel del 10 %, "
                "inferior al 30 % predeterminado de Global Forest Watch, "
                "por lo que los totales son mayores que sus cifras "
                "predeterminadas. Otra "
                "cobertura arbórea es bosque no natural, como plantaciones "
                "y cultivos arbóreos, más la pérdida fuera de las clases "
                "forestales de 2020. El bosque natural es más amplio que "
                "el bosque primario: incluye el bosque natural regenerado y "
                "secundario y excluye las plantaciones. La pérdida de "
                "cobertura arbórea no es lo mismo que la deforestación."
            ),
            "fr": (
                "La carte des terres naturelles du SBTN est une référence "
                "de 2020 : la répartition couvre donc la perte à partir de "
                "2021. Un seuil de densité du couvert de 10 % s'applique, "
                "inférieur aux 30 % par défaut de Global Forest Watch, si "
                "bien que les totaux dépassent ses chiffres par défaut. "
                "L'autre couvert "
                "arboré correspond aux forêts non naturelles, comme les "
                "plantations et les cultures arborées, ainsi qu'à la perte "
                "hors des classes forestières de 2020. La forêt naturelle "
                "est plus large que la forêt primaire : elle comprend les "
                "forêts naturelles régénérées et secondaires et exclut les "
                "plantations. La perte de couvert arboré n'équivaut pas à "
                "la déforestation."
            ),
            "pt": (
                "O Mapa de Terras Naturais do SBTN é uma linha de base de "
                "2020, então a divisão cobre a perda a partir de 2021. "
                "Aplica-se um limiar de densidade de dossel de 10%, abaixo "
                "do padrão de 30% do Global Forest Watch, por isso os "
                "totais são maiores que os seus números padrão. Outra "
                "cobertura arbórea é floresta não "
                "natural, como plantações e cultivos arbóreos, mais a "
                "perda fora das classes florestais de 2020. A floresta "
                "natural é mais ampla que a floresta primária: inclui "
                "floresta natural regenerada e secundária e exclui "
                "plantações. Perda de cobertura arbórea não é o mesmo que "
                "desmatamento."
            ),
            "id": (
                "Peta Lahan Alami SBTN adalah garis dasar tahun 2020, "
                "sehingga pembagian ini mencakup kehilangan sejak 2021. "
                "Ambang kerapatan tajuk 10% diterapkan, lebih rendah "
                "daripada bawaan 30% Global Forest Watch, sehingga totalnya "
                "lebih tinggi daripada angka bawaannya. Tutupan pohon "
                "lainnya adalah hutan "
                "non-alami, seperti perkebunan dan tanaman pohon, ditambah "
                "kehilangan di luar kelas hutan tahun 2020. Hutan alam "
                "lebih luas daripada hutan primer: mencakup hutan alam yang "
                "beregenerasi dan sekunder serta tidak termasuk perkebunan. "
                "Kehilangan tutupan pohon tidak sama dengan deforestasi."
            ),
            "de": (
                "Die SBTN-Karte natürlicher Flächen ist eine Basislinie "
                "von 2020, daher umfasst die Aufteilung den Verlust ab "
                "2021. Es gilt eine Kronendichte-Schwelle von 10 %, "
                "niedriger als der Standard von Global Forest Watch (30 %), "
                "daher liegen die Summen über dessen Standardwerten. "
                "Sonstiger Baumbestand ist nicht "
                "natürlicher Wald, etwa Plantagen und Baumkulturen, sowie "
                "Verlust außerhalb der Waldklassen von 2020. Naturwald ist "
                "weiter gefasst als Primärwald: Er umfasst regenerierten "
                "und sekundären Naturwald und schließt Plantagen aus. "
                "Baumbestandsverlust ist nicht dasselbe wie Entwaldung."
            ),
            "it": (
                "La mappa delle terre naturali SBTN è una base di "
                "riferimento del 2020, quindi la suddivisione copre la "
                "perdita dal 2021. Si applica una soglia di densità della "
                "chioma del 10%, inferiore al 30% predefinito di Global "
                "Forest Watch, quindi i totali sono superiori ai suoi valori "
                "predefiniti. L'altra "
                "copertura arborea è foresta non naturale, come piantagioni "
                "e colture arboree, più la perdita al di fuori delle classi "
                "forestali del 2020. La foresta naturale è più ampia della "
                "foresta primaria: include la foresta naturale rigenerata e "
                "secondaria ed esclude le piantagioni. La perdita di "
                "copertura arborea non equivale alla deforestazione."
            ),
            "nl": (
                "De SBTN-kaart van natuurlijke gebieden is een basislijn "
                "uit 2020, dus de verdeling betreft verlies vanaf 2021. Er "
                "geldt een drempel voor kroondichtheid van 10%, lager dan de "
                "standaarddrempel van 30% van Global Forest Watch, dus de "
                "totalen liggen hoger dan de standaardcijfers daarvan. "
                "Overige boomkroonbedekking is "
                "niet-natuurlijk bos, zoals plantages en boomgewassen, plus "
                "verlies buiten de bosklassen van 2020. Natuurlijk bos is "
                "ruimer dan oerbos: het omvat geregenereerd en secundair "
                "natuurlijk bos en sluit plantages uit. Verlies aan "
                "boomkroonbedekking is niet hetzelfde als ontbossing."
            ),
            "ru": (
                "Карта природных земель SBTN — это базовая линия 2020 "
                "года, поэтому разбивка охватывает потери с 2021 года. "
                "Применяется порог сомкнутости полога 10%, ниже "
                "стандартного порога Global Forest Watch в 30%, поэтому "
                "итоги выше его стандартных показателей. Прочий древесный "
                "покров — это неестественные "
                "леса, например плантации и древесные культуры, а также "
                "потери за пределами лесных классов 2020 года. "
                "Естественный лес — более широкое понятие, чем первичный "
                "лес: он включает восстановившиеся и вторичные "
                "естественные леса и исключает плантации. Потеря "
                "древесного покрова — не то же самое, что обезлесение."
            ),
            "zh": (
                "SBTN自然土地地图以2020年为基线，因此该划分涵盖2021年起的"
                "损失。应用10%的冠层密度阈值，低于Global Forest Watch默认的"
                "30%，因此总量高于其默认数据。"
                "其他树木覆盖指非天然林（如人工林和树木作物），以及2020年"
                "森林类别以外的损失。天然林的范围比原始林更广：它包括再生林"
                "和次生天然林，不包括人工林。树木覆盖损失并不等同于毁林。"
            ),
            "ar": (
                "خريطة الأراضي الطبيعية لـ SBTN هي خط أساس لعام 2020، لذا "
                "يغطي التقسيم الفقدان منذ عام 2021. يُطبَّق حد لكثافة الظلة "
                "قدره 10%، وهو أقل من الحد الافتراضي لـ Global Forest Watch "
                "البالغ 30%، لذا تكون المجاميع أعلى من أرقامه الافتراضية. "
                "الغطاء الشجري الآخر هو الغابات "
                "غير الطبيعية، مثل المزارع والمحاصيل الشجرية، إضافة إلى "
                "الفقدان خارج فئات الغابات لعام 2020. الغابة الطبيعية "
                "أوسع من الغابة الأولية: فهي تشمل الغابات الطبيعية "
                "المتجددة والثانوية وتستبعد المزارع. فقدان الغطاء الشجري "
                "ليس هو نفسه إزالة الغابات."
            ),
            "hi": (
                "SBTN प्राकृतिक भूमि मानचित्र 2020 की आधार रेखा है, इसलिए "
                "यह विभाजन 2021 से हुई हानि को कवर करता है। 10% वितान घनत्व "
                "सीमा लागू है, जो Global Forest Watch की डिफ़ॉल्ट 30% सीमा "
                "से कम है, इसलिए कुल आंकड़े उसके डिफ़ॉल्ट आंकड़ों से अधिक "
                "हैं। अन्य वृक्ष आवरण "
                "गैर-प्राकृतिक वन है, जैसे बागान और वृक्ष फसलें, साथ ही "
                "2020 के वन वर्गों के बाहर की हानि। प्राकृतिक वन प्राथमिक "
                "वन से व्यापक है: इसमें पुनर्जीवित और द्वितीयक प्राकृतिक वन "
                "शामिल हैं और बागान शामिल नहीं हैं। वृक्ष आवरण हानि "
                "वनोन्मूलन के समान नहीं है।"
            ),
            "vi": (
                "Bản đồ Đất tự nhiên SBTN là đường cơ sở năm 2020, nên "
                "phần phân chia bao gồm diện tích mất từ năm 2021. "
                "Áp dụng ngưỡng mật độ tán 10%, thấp hơn ngưỡng mặc định "
                "30% của Global Forest Watch, nên tổng số cao hơn số liệu "
                "mặc định. Độ "
                "che phủ cây khác là rừng không tự nhiên, như rừng trồng và "
                "cây trồng lâu năm, cộng với diện tích mất ngoài các lớp "
                "rừng năm 2020. Rừng tự nhiên rộng hơn rừng nguyên sinh: "
                "bao gồm rừng tự nhiên tái sinh và thứ sinh, không bao gồm "
                "rừng trồng. Mất độ che phủ cây không giống với phá rừng."
            ),
            "sw": (
                "Ramani ya Ardhi Asilia ya SBTN ni msingi wa mwaka 2020, "
                "kwa hiyo mgawanyo huu unashughulikia upotevu kuanzia "
                "2021. Kizingiti cha msongamano wa mwavuli cha asilimia 10 "
                "kinatumika, chini ya kiwango cha kawaida cha Global Forest "
                "Watch cha asilimia 30, kwa hiyo jumla ni kubwa kuliko "
                "takwimu zake za kawaida. Uoto "
                "mwingine wa miti ni msitu usio wa asili, kama mashamba ya "
                "miti na mazao ya miti, pamoja na upotevu nje ya madaraja "
                "ya misitu ya 2020. Msitu wa asili ni mpana kuliko msitu wa "
                "awali: unajumuisha msitu wa asili uliozaliwa upya na wa "
                "pili, na hauhusishi mashamba ya miti. Upotevu wa uoto wa "
                "miti si sawa na ukataji miti."
            ),
            "tr": (
                "SBTN Doğal Alanlar Haritası 2020 yılını temel alır, bu "
                "nedenle ayrım 2021'den itibaren kaybı kapsar. %10'luk bir "
                "taç yoğunluğu eşiği uygulanır; bu eşik Global Forest "
                "Watch'un varsayılan %30 eşiğinden düşük olduğundan "
                "toplamlar onun varsayılan değerlerinden yüksektir. Diğer "
                "ağaç örtüsü, plantasyonlar ve ağaç "
                "ürünleri gibi doğal olmayan ormanlar ile 2020 orman "
                "sınıfları dışındaki kayıptır. Doğal orman, birincil "
                "ormandan daha geniştir: yenilenmiş ve ikincil doğal "
                "ormanları kapsar, plantasyonları kapsamaz. Ağaç örtüsü "
                "kaybı ormansızlaşma ile aynı şey değildir."
            ),
        },
        "analysis_template.forest_loss_drivers.label": {
            "en": "Forest loss and its drivers",
            "es": "Pérdida forestal y sus causas",
            "fr": "Perte forestière et ses facteurs",
            "pt": "Perda florestal e seus fatores",
            "id": "Kehilangan hutan dan pemicunya",
            "de": "Waldverlust und seine Ursachen",
            "it": "Perdita forestale e i suoi fattori",
            "nl": "Bosverlies en de oorzaken ervan",
            "ru": "Потеря лесов и её причины",
            "zh": "森林损失及其驱动因素",
            "ar": "فقدان الغابات ومسبباته",
            "hi": "वन हानि और उसके कारक",
            "vi": "Mất rừng và các nguyên nhân",
            "sw": "Upotevu wa misitu na vichocheo vyake",
            "tr": "Orman kaybı ve etkenleri",
        },
        "analysis_template.forest_loss_drivers.title": {
            "en": "Tree cover loss and drivers in {aoi_name}",
            "es": "Pérdida de cobertura arbórea y sus causas en {aoi_name}",
            "fr": "Perte de couvert arboré et ses facteurs à {aoi_name}",
            "pt": "Perda de cobertura arbórea e seus fatores em {aoi_name}",
            "id": "Kehilangan tutupan pohon dan pemicunya di {aoi_name}",
            "de": "Baumbestandsverlust und Ursachen in {aoi_name}",
            "it": "Perdita di copertura arborea e fattori a {aoi_name}",
            "nl": "Verlies aan boomkroonbedekking en oorzaken in {aoi_name}",
            "ru": "Потеря древесного покрова и её причины: {aoi_name}",
            "zh": "{aoi_name}的树木覆盖损失及其驱动因素",
            "ar": "فقدان الغطاء الشجري ومسبباته في {aoi_name}",
            "hi": "{aoi_name} में वृक्ष आवरण हानि और उसके कारक",
            "vi": "Mất độ che phủ cây và nguyên nhân tại {aoi_name}",
            "sw": "Upotevu wa uoto wa miti na vichocheo vyake katika {aoi_name}",
            "tr": "{aoi_name} için ağaç örtüsü kaybı ve etkenleri",
        },
        "analysis_template.forest_loss_drivers.description": {
            "en": "Tree cover loss per year, the dominant drivers of the loss and a map of where it happened. Tree cover loss is not the same as deforestation.",
            "es": (
                "Pérdida de cobertura arbórea por año, las causas "
                "dominantes de la pérdida y un mapa de dónde se produjo. "
                "La pérdida de cobertura arbórea no es lo mismo que la "
                "deforestación."
            ),
            "fr": (
                "La perte de couvert arboré par an, les facteurs "
                "dominants de la perte et une carte des endroits où elle "
                "a eu lieu. La perte de couvert arboré n'est pas la même "
                "chose que la déforestation."
            ),
            "pt": "Perda de cobertura arbórea por ano, os fatores dominantes da perda e um mapa de onde ela ocorreu. Perda de cobertura arbórea não é o mesmo que desmatamento.",
            "id": "Kehilangan tutupan pohon per tahun, pemicu dominan kehilangan tersebut, dan peta lokasi terjadinya. Kehilangan tutupan pohon tidak sama dengan deforestasi.",
            "de": "Baumbestandsverlust pro Jahr, die dominanten Ursachen des Verlusts und eine Karte, wo er stattfand. Baumbestandsverlust ist nicht dasselbe wie Entwaldung.",
            "it": (
                "La perdita di copertura arborea per anno, i fattori "
                "dominanti della perdita e una mappa di dove è avvenuta. "
                "La perdita di copertura arborea non equivale alla "
                "deforestazione."
            ),
            "nl": (
                "Verlies aan boomkroonbedekking per jaar, de dominante "
                "oorzaken van het verlies en een kaart van waar het "
                "plaatsvond. Verlies aan boomkroonbedekking is niet "
                "hetzelfde als ontbossing."
            ),
            "ru": "Потеря древесного покрова по годам, основные причины потери и карта мест, где она произошла. Потеря древесного покрова не равнозначна обезлесению.",
            "zh": "按年份的树木覆盖损失、损失的主要驱动因素以及损失发生位置的地图。树木覆盖损失不等同于毁林。",
            "ar": "فقدان الغطاء الشجري سنويًا، والمسببات الرئيسية للفقدان، وخريطة لمواقع حدوثه. فقدان الغطاء الشجري ليس هو نفسه إزالة الغابات.",
            "hi": "प्रति वर्ष वृक्ष आवरण हानि, हानि के प्रमुख कारक और यह कहाँ हुई इसका मानचित्र। वृक्ष आवरण हानि वनों की कटाई के समान नहीं है।",
            "vi": "Mất độ che phủ cây theo năm, các nguyên nhân chính gây mất và bản đồ nơi xảy ra. Mất độ che phủ cây không đồng nghĩa với phá rừng.",
            "sw": "Upotevu wa uoto wa miti kwa mwaka, vichocheo vikuu vya upotevu huo na ramani ya mahali ulipotokea. Upotevu wa uoto wa miti si sawa na ukataji wa misitu.",
            "tr": "Yıllara göre ağaç örtüsü kaybı, kaybın baskın etkenleri ve nerede gerçekleştiğini gösteren bir harita. Ağaç örtüsü kaybı ormansızlaşma ile aynı şey değildir.",
        },
        # Facts of the forest-loss-drivers template, from its charts. The
        # builder formats {total} and {value} in hectares.
        "analysis_template.forest_loss_drivers.total": {
            "en": "From {start_year} to {end_year}, {aoi_name} lost {total} ha of tree cover.",
            "es": "De {start_year} a {end_year}, {aoi_name} perdió {total} ha de cobertura arbórea.",
            "fr": "De {start_year} à {end_year}, {aoi_name} a perdu {total} ha de couvert arboré.",
            "pt": "De {start_year} a {end_year}, {aoi_name} perdeu {total} ha de cobertura arbórea.",
            "id": "Dari {start_year} hingga {end_year}, {aoi_name} kehilangan {total} ha tutupan pohon.",
            "de": "Von {start_year} bis {end_year} verlor {aoi_name} {total} ha Baumbestand.",
            "it": "Dal {start_year} al {end_year}, {aoi_name} ha perso {total} ha di copertura arborea.",
            "nl": "Van {start_year} tot {end_year} verloor {aoi_name} {total} ha boomkroonbedekking.",
            "ru": "С {start_year} по {end_year} год потеря древесного покрова в {aoi_name} составила {total} га.",
            "zh": "{start_year}年至{end_year}年，{aoi_name}损失了{total}公顷树木覆盖。",
            "ar": "من {start_year} إلى {end_year}، فقدت {aoi_name} {total} هكتار من الغطاء الشجري.",
            "hi": "{start_year} से {end_year} तक, {aoi_name} ने {total} हेक्टेयर वृक्ष आवरण खोया।",
            "vi": "Từ {start_year} đến {end_year}, {aoi_name} đã mất {total} ha độ che phủ cây.",
            "sw": "Kuanzia {start_year} hadi {end_year}, {aoi_name} ilipoteza hekta {total} za uoto wa miti.",
            "tr": "{start_year}-{end_year} döneminde {aoi_name} {total} ha ağaç örtüsü kaybetti.",
        },
        "analysis_template.forest_loss_drivers.peak": {
            "en": "The most tree cover loss was in {category}, with {value} ha.",
            "es": "La mayor pérdida de cobertura arbórea se produjo en {category}, con {value} ha.",
            "fr": "La perte de couvert arboré la plus élevée a eu lieu en {category}, avec {value} ha.",
            "pt": "A maior perda de cobertura arbórea ocorreu em {category}, com {value} ha.",
            "id": "Kehilangan tutupan pohon terbesar terjadi pada {category}, seluas {value} ha.",
            "de": "Der höchste Baumbestandsverlust war {category} mit {value} ha.",
            "it": "La perdita di copertura arborea più elevata è stata nel {category}, con {value} ha.",
            "nl": "Het meeste verlies aan boomkroonbedekking was in {category}, met {value} ha.",
            "ru": "Наибольшая потеря древесного покрова пришлась на {category} год: {value} га.",
            "zh": "树木覆盖损失最多的年份是{category}年，为{value}公顷。",
            "ar": "كان أكبر فقدان للغطاء الشجري في عام {category}، بمساحة {value} هكتار.",
            "hi": "सबसे अधिक वृक्ष आवरण हानि {category} में हुई, {value} हेक्टेयर।",
            "vi": "Mất độ che phủ cây nhiều nhất vào năm {category}, với {value} ha.",
            "sw": "Upotevu mkubwa zaidi wa uoto wa miti ulikuwa mwaka {category}, hekta {value}.",
            "tr": "En fazla ağaç örtüsü kaybı {value} ha ile {category} yılında yaşandı.",
        },
        "analysis_template.forest_loss_drivers.top_driver": {
            "en": "The leading driver was {category}: {share} of the loss with a known driver ({value} ha of {total} ha).",
            "es": "La causa principal fue {category}: el {share} de la pérdida con causa conocida ({value} ha de {total} ha).",
            "fr": "Le facteur principal était {category} : {share} de la perte dont le facteur est connu ({value} ha sur {total} ha).",
            "pt": "O fator principal foi {category}: {share} da perda com fator conhecido ({value} ha de {total} ha).",
            "id": "Pemicu utamanya adalah {category}: {share} dari kehilangan dengan pemicu yang diketahui ({value} ha dari {total} ha).",
            "de": "Die Hauptursache war {category}: {share} des Verlusts mit bekannter Ursache ({value} ha von {total} ha).",
            "it": "Il fattore principale è stato {category}: il {share} della perdita con fattore noto ({value} ha su {total} ha).",
            "nl": "De belangrijkste oorzaak was {category}: {share} van het verlies met een bekende oorzaak ({value} ha van {total} ha).",
            "ru": "Основная причина: {category}, {share} потерь с известной причиной ({value} га из {total} га).",
            "zh": "主要驱动因素是{category}：占已知驱动因素损失的{share}（{total}公顷中的{value}公顷）。",
            "ar": "كان المسبب الرئيسي هو {category}: {share} من الفقدان المعروف مسببه ({value} هكتار من أصل {total} هكتار).",
            "hi": "प्रमुख कारक {category} था: ज्ञात कारक वाली हानि का {share} ({total} हेक्टेयर में से {value} हेक्टेयर)।",
            "vi": "Nguyên nhân hàng đầu là {category}: {share} diện tích mất có nguyên nhân đã biết ({value} ha trên {total} ha).",
            "sw": "Kichocheo kikuu kilikuwa {category}: {share} ya upotevu wenye kichocheo kinachojulikana (hekta {value} kati ya hekta {total}).",
            "tr": "Başlıca etken {category} oldu: etkeni bilinen kaybın {share} kadarı ({total} ha alanın {value} ha kadarı).",
        },
        # The text widget of the forest-loss-drivers template: markdown,
        # no placeholders.
        "analysis_template.forest_loss_drivers.note": {
            "en": (
                "**How to read this section**\n\n"
                "Tree cover loss is the removal of tree canopy for any "
                "reason, including harvesting, fire, disease and storms. "
                "It is not the same as deforestation: it includes "
                "plantation harvests, and the data does not track "
                "regrowth.\n\n"
                "Loss is counted where tree canopy covered at least 30% "
                "of the land in 2000.\n\n"
                "Drivers are mapped at about 1 km: each cell shows the "
                "dominant driver of its loss from 2001 to 2025, not the "
                "cause of each event, so the split in a small area is "
                "coarse."
            ),
            "es": (
                "**Cómo leer esta sección**\n\n"
                "La pérdida de cobertura arbórea es la eliminación del "
                "dosel arbóreo por cualquier motivo, incluidos la "
                "cosecha, los incendios, las enfermedades y las "
                "tormentas. No es lo mismo que la deforestación: incluye "
                "la cosecha de plantaciones, y los datos no registran la "
                "regeneración.\n\n"
                "La pérdida se cuenta donde el dosel arbóreo cubría al "
                "menos el 30 % del terreno en 2000.\n\n"
                "Las causas se cartografían a cerca de 1 km: cada celda "
                "muestra la causa dominante de su pérdida de 2001 a 2025, "
                "no la causa de cada evento, por lo que la división en un "
                "área pequeña es aproximada."
            ),
            "fr": (
                "**Comment lire cette section**\n\n"
                "La perte de couvert arboré est la disparition du couvert "
                "arboré pour quelque raison que ce soit, y compris la "
                "récolte, les incendies, les maladies et les tempêtes. Ce "
                "n'est pas la même chose que la déforestation : elle "
                "comprend la récolte des plantations, et les données ne "
                "suivent pas la repousse.\n\n"
                "La perte est comptée là où le couvert arboré couvrait au "
                "moins 30 % du sol en 2000.\n\n"
                "Les facteurs sont cartographiés à environ 1 km : chaque "
                "cellule indique le facteur dominant de sa perte de 2001 "
                "à 2025, et non la cause de chaque événement ; la "
                "répartition dans une petite zone est donc approximative."
            ),
            "pt": (
                "**Como ler esta seção**\n\n"
                "A perda de cobertura arbórea é a remoção do dossel "
                "arbóreo por qualquer motivo, incluindo colheita, "
                "incêndios, doenças e tempestades. Não é o mesmo que "
                "desmatamento: inclui a colheita de plantações, e os "
                "dados não acompanham a regeneração.\n\n"
                "A perda é contada onde o dossel arbóreo cobria pelo "
                "menos 30% do terreno em 2000.\n\n"
                "Os fatores são mapeados a cerca de 1 km: cada célula "
                "mostra o fator dominante da sua perda de 2001 a 2025, "
                "não a causa de cada evento, por isso a divisão em uma "
                "área pequena é aproximada."
            ),
            "id": (
                "**Cara membaca bagian ini**\n\n"
                "Kehilangan tutupan pohon adalah hilangnya kanopi pohon "
                "karena alasan apa pun, termasuk pemanenan, kebakaran, "
                "penyakit, dan badai. Ini tidak sama dengan deforestasi: "
                "termasuk pemanenan hutan tanaman, dan data tidak melacak "
                "pertumbuhan kembali.\n\n"
                "Kehilangan dihitung di tempat kanopi pohon menutupi "
                "setidaknya 30% lahan pada tahun 2000.\n\n"
                "Pemicu dipetakan pada resolusi sekitar 1 km: setiap sel "
                "menunjukkan pemicu dominan kehilangannya dari 2001 "
                "hingga 2025, bukan penyebab setiap kejadian, sehingga "
                "pembagian di area kecil bersifat kasar."
            ),
            "de": (
                "**So lesen Sie diesen Abschnitt**\n\n"
                "Baumbestandsverlust ist der Verlust des Kronendachs aus "
                "beliebigem Grund, etwa durch Holzernte, Feuer, "
                "Krankheiten und Stürme. Er ist nicht dasselbe wie "
                "Entwaldung: Er umfasst die Ernte von Plantagen, und die "
                "Daten erfassen kein Nachwachsen.\n\n"
                "Verlust wird gezählt, wo das Kronendach im Jahr 2000 "
                "mindestens 30 % der Fläche bedeckte.\n\n"
                "Die Ursachen sind in Zellen von etwa 1 km kartiert: Jede "
                "Zelle zeigt die dominante Ursache ihres Verlusts von "
                "2001 bis 2025, nicht die Ursache jedes einzelnen "
                "Ereignisses. In einem kleinen Gebiet ist die Aufteilung "
                "daher grob."
            ),
            "it": (
                "**Come leggere questa sezione**\n\n"
                "La perdita di copertura arborea è la rimozione della "
                "chioma degli alberi per qualsiasi motivo, inclusi "
                "raccolta, incendi, malattie e tempeste. Non equivale "
                "alla deforestazione: include la raccolta nelle "
                "piantagioni, e i dati non tengono traccia della "
                "ricrescita.\n\n"
                "La perdita è conteggiata dove la chioma degli alberi "
                "copriva almeno il 30% del terreno nel 2000.\n\n"
                "I fattori sono mappati a circa 1 km: ogni cella mostra "
                "il fattore dominante della sua perdita dal 2001 al 2025, "
                "non la causa di ogni evento, quindi in un'area piccola "
                "la ripartizione è approssimativa."
            ),
            "nl": (
                "**Zo leest u deze sectie**\n\n"
                "Verlies aan boomkroonbedekking is het verdwijnen van het "
                "bladerdak om welke reden dan ook, waaronder houtoogst, "
                "brand, ziekte en stormen. Het is niet hetzelfde als "
                "ontbossing: het omvat de oogst van plantages, en de "
                "gegevens volgen geen hergroei.\n\n"
                "Verlies wordt geteld waar het bladerdak in 2000 ten "
                "minste 30% van het land bedekte.\n\n"
                "Oorzaken zijn in kaart gebracht op ongeveer 1 km: elke "
                "cel toont de dominante oorzaak van het verlies van 2001 "
                "tot 2025, niet de oorzaak van elke gebeurtenis, dus in "
                "een klein gebied is de verdeling grof."
            ),
            "ru": (
                "**Как читать этот раздел**\n\n"
                "Потеря древесного покрова означает исчезновение полога "
                "деревьев по любой причине, включая рубки, пожары, "
                "болезни и бури. Это не то же самое, что обезлесение: "
                "сюда входит заготовка древесины на плантациях, а данные "
                "не отслеживают восстановление.\n\n"
                "Потеря учитывается там, где в 2000 году полог деревьев "
                "покрывал не менее 30% площади.\n\n"
                "Причины картированы с разрешением около 1 км: каждая "
                "ячейка показывает основную причину потерь в ней с 2001 "
                "по 2025 год, а не причину каждого события, поэтому для "
                "небольшой территории распределение приблизительное."
            ),
            "zh": (
                "**如何阅读本部分**\n\n"
                "树木覆盖损失是指因任何原因造成的树冠消失，包括采伐、火灾、病害和风暴。它不等同于毁林：其中包括人工林采伐，且数据不追踪再生情况。\n\n"
                "损失的统计范围为2000年树冠覆盖度至少达到30%的土地。\n\n"
                "驱动因素按约1公里的网格绘制：每个网格显示其2001年至2025年损失的主要驱动因素，而非每次事件的原因，因此小区域内的划分较为粗略。"
            ),
            "ar": (
                "**كيفية قراءة هذا القسم**\n\n"
                "فقدان الغطاء الشجري هو إزالة ظلة الأشجار لأي سبب، بما في "
                "ذلك الحصاد والحرائق والأمراض والعواصف. وهو ليس نفس إزالة "
                "الغابات: فهو يشمل حصاد المزارع الشجرية، ولا تتتبع "
                "البيانات إعادة النمو.\n\n"
                "يُحتسب الفقدان حيث كانت ظلة الأشجار تغطي 30% على الأقل "
                "من الأرض في عام 2000.\n\n"
                "رُسمت المسببات على خرائط بدقة تقارب 1 كم: تُظهر كل خلية "
                "المسبب الرئيسي للفقدان فيها من 2001 إلى 2025، وليس سبب "
                "كل حدث، لذا يكون التقسيم في المناطق الصغيرة تقريبيًا."
            ),
            "hi": (
                "**इस खंड को कैसे पढ़ें**\n\n"
                "वृक्ष आवरण हानि किसी भी कारण से वृक्ष छत्र का हटना है, "
                "जिसमें कटाई, आग, रोग और तूफ़ान शामिल हैं। यह वनों की "
                "कटाई के समान नहीं है: इसमें बागानों की कटाई शामिल है, और "
                "डेटा पुनर्वृद्धि को ट्रैक नहीं करता।\n\n"
                "हानि वहाँ गिनी जाती है जहाँ 2000 में वृक्ष छत्र ने कम से "
                "कम 30% भूमि को ढका था।\n\n"
                "कारकों का मानचित्रण लगभग 1 किमी पर किया गया है: प्रत्येक "
                "सेल 2001 से 2025 तक अपनी हानि का प्रमुख कारक दिखाता है, "
                "हर घटना का कारण नहीं, इसलिए छोटे क्षेत्र में विभाजन मोटा "
                "होता है।"
            ),
            "vi": (
                "**Cách đọc phần này**\n\n"
                "Mất độ che phủ cây là việc tán cây bị mất vì bất kỳ lý "
                "do nào, bao gồm khai thác, cháy, dịch bệnh và bão. Điều "
                "này không đồng nghĩa với phá rừng: nó bao gồm cả khai "
                "thác rừng trồng, và dữ liệu không theo dõi việc tái "
                "sinh.\n\n"
                "Diện tích mất được tính ở những nơi tán cây che phủ ít "
                "nhất 30% diện tích đất vào năm 2000.\n\n"
                "Nguyên nhân được lập bản đồ ở độ phân giải khoảng 1 km: "
                "mỗi ô cho thấy nguyên nhân chính gây mất độ che phủ "
                "trong ô đó từ 2001 đến 2025, không phải nguyên nhân của "
                "từng sự kiện, vì vậy việc phân chia ở khu vực nhỏ chỉ "
                "mang tính tương đối."
            ),
            "sw": (
                "**Jinsi ya kusoma sehemu hii**\n\n"
                "Upotevu wa uoto wa miti ni kuondolewa kwa mwavuli wa "
                "miti kwa sababu yoyote, ikiwemo uvunaji, moto, magonjwa "
                "na dhoruba. Si sawa na ukataji wa misitu: unajumuisha "
                "uvunaji wa mashamba ya miti, na data haifuatilii uotaji "
                "upya.\n\n"
                "Upotevu huhesabiwa mahali ambapo mwavuli wa miti "
                "ulifunika angalau 30% ya ardhi mwaka 2000.\n\n"
                "Vichocheo vimechorwa kwenye ramani kwa takriban kilomita "
                "1: kila seli inaonyesha kichocheo kikuu cha upotevu wake "
                "kuanzia 2001 hadi 2025, si chanzo cha kila tukio, hivyo "
                "mgawanyo katika eneo dogo ni wa jumla."
            ),
            "tr": (
                "**Bu bölüm nasıl okunur**\n\n"
                "Ağaç örtüsü kaybı, hasat, yangın, hastalık ve fırtınalar "
                "dahil herhangi bir nedenle ağaç tacının ortadan "
                "kalkmasıdır. Ormansızlaşma ile aynı şey değildir: "
                "plantasyon hasatlarını da içerir ve veriler yeniden "
                "büyümeyi izlemez.\n\n"
                "Kayıp, 2000 yılında ağaç tacının arazinin en az %30'unu "
                "kapladığı yerlerde sayılır.\n\n"
                "Etkenler yaklaşık 1 km çözünürlükte haritalanmıştır: her "
                "hücre, 2001-2025 dönemindeki kaybının baskın etkenini "
                "gösterir, her olayın nedenini değil; bu nedenle küçük "
                "bir alandaki dağılım kabadır."
            ),
        },
    }
)


def _extract_text(content) -> str:
    """Normalize a LangChain message `.content` (str, or a list of text /
    content-block parts, depending on provider) into plain text."""
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict):
            parts.append(block.get("text", ""))
    return "".join(parts)


async def _translate_template(key: str, english: str, language: str) -> str:
    cache_key = (key, language)
    cached = _translation_cache.get(cache_key)
    if cached is not None:
        return cached

    prompt = (
        f"Translate the following message template into {language_name(language)}. "
        "It contains placeholders like {{name}} written with curly braces — "
        "copy every placeholder exactly as-is (same braces, same name, same "
        "position makes sense in the translation) and translate only the "
        "surrounding natural-language text. Reply with only the translated "
        "template, no explanation.\n\n"
        f"Template:\n{english}"
    )
    try:
        response = await SMALL_MODEL.ainvoke(
            prompt, config={"run_name": "translate_template"}
        )
        translated = _extract_text(response.content).strip() or english
    except Exception:
        logger.exception("i18n_translation_failed", key=key, language=language)
        translated = english

    _translation_cache[cache_key] = translated
    return translated


async def t(key: str, language: Optional[str] = None, **kwargs) -> str:
    """Render message `key` in `language`, formatting in `kwargs`.

    Falls back to English if `key` is unknown. For a `language` not in
    MESSAGES[key], translates the English template on the fly (cached
    thereafter) rather than rendering in English.
    """
    templates = MESSAGES.get(key)
    if templates is None:
        logger.warning("i18n_missing_key", key=key)
        return ""

    language = language or DEFAULT_LANGUAGE
    template = templates.get(language)
    if template is None:
        template = await _translate_template(
            key, templates[DEFAULT_LANGUAGE], language
        )
    return template.format(**kwargs)

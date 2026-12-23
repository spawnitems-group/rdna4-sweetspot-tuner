"""Shared interface vocabulary. de|en|fr|es|pt|uk|hi|ja|zh|ar"""
COMMON = """
Suche|Search|Recherche|Buscar|Buscar|Пошук|खोज|探索|搜索|بحث
Feintuning|Fine-tune|Réglages|Ajustes|Ajustes|Налаштування|समायोजन|微調整|微调|ضبط دقيق
Profile|Profiles|Profils|Perfiles|Perfis|Профілі|प्रोफ़ाइल|プロファイル|配置|الملفات
Protokoll|Log|Journal|Registro|Registro|Журнал|लॉग|ログ|日志|السجل
Profil|Profile|Profil|Perfil|Perfil|Профіль|प्रोफ़ाइल|プロファイル|配置|ملف تعريف
Diagnose|Diagnostics|Diagnostic|Diagnóstico|Diagnóstico|Діагностика|निदान|診断|诊断|التشخيص
Einstellungen|Settings|Paramètres|Configuración|Definições|Параметри|सेटिंग|設定|设置|الإعدادات
Sprache|Language|Langue|Idioma|Idioma|Мова|भाषा|言語|语言|اللغة
Hell|Light|Clair|Claro|Claro|Світла|हल्का|ライト|浅色|فاتح
Dunkel|Dark|Sombre|Oscuro|Escuro|Темна|गहरा|ダーク|深色|داكن
Diagnose speichern|Save diagnostics|Enregistrer le diagnostic|Guardar diagnóstico|Salvar diagnóstico|Зберегти діагностику|निदान सहेजें|診断を保存|保存诊断|حفظ التشخيص
Neu verbinden|Reconnect|Reconnecter|Reconectar|Reconectar|Підключити знову|फिर जोड़ें|再接続|重新连接|إعادة الاتصال
Grafikkarte|Graphics card|Carte graphique|Tarjeta gráfica|Placa gráfica|Відеокарта|ग्राफ़िक्स कार्ड|グラフィックカード|显卡|بطاقة الرسومات
Hotspot|Hotspot|Point chaud|Punto caliente|Ponto quente|Гаряча точка|हॉटस्पॉट|ホットスポット|热点|أسخن نقطة
VRAM-Temperatur|VRAM temperature|Temp. VRAM|Temp. de VRAM|Temp. da VRAM|Темп. VRAM|VRAM तापमान|VRAM 温度|显存温度|حرارة ذاكرة الفيديو
GPU-Takt|GPU clock|Fréquence GPU|Reloj GPU|Clock da GPU|Частота GPU|GPU क्लॉक|GPU クロック|GPU 频率|تردد المعالج
Leistung|Power|Puissance|Potencia|Potência|Потужність|पावर|消費電力|功耗|الطاقة
Lüfter|Fan|Ventilateur|Ventilador|Ventoinha|Вентилятор|पंखा|ファン|风扇|المروحة
U/min|RPM|tr/min|rpm|rpm|об/хв|RPM|RPM|转/分|د/د
GPU-Spannung|GPU voltage|Tension GPU|Voltaje GPU|Tensão da GPU|Напруга GPU|GPU वोल्टेज|GPU 電圧|GPU 电压|جهد المعالج
VRAM-Takt|VRAM clock|Fréquence VRAM|Reloj VRAM|Clock da VRAM|Частота VRAM|VRAM क्लॉक|VRAM クロック|显存频率|تردد ذاكرة الفيديو
Jetzt|Now|Maintenant|Ahora|Agora|Зараз|अभी|現在|现在|الآن
GPU-Temperatur|GPU temperature|Temp. GPU|Temp. GPU|Temp. da GPU|Темп. GPU|GPU तापमान|GPU 温度|GPU 温度|حرارة المعالج
Effektiver Takt|Effective clock|Fréquence réelle|Reloj efectivo|Clock efetivo|Реальна частота|प्रभावी क्लॉक|実効クロック|有效频率|التردد الفعلي
ECC korrigiert|ECC corrected|ECC corrigées|ECC corregidos|ECC corrigidos|Виправлено ECC|ECC से सुधारी गईं|ECC 訂正済み|ECC 已纠正|صححها ECC
Unkorrigiert|Uncorrected|Non corrigées|Sin corregir|Não corrigidos|Не виправлено|बिना सुधार|未訂正|未纠正|لم تُصحّح
SIMULATION|SIMULATION|SIMULATION|SIMULACIÓN|SIMULAÇÃO|СИМУЛЯЦІЯ|सिमुलेशन|シミュレーション|模拟|محاكاة
HARDWARE|HARDWARE|MATÉRIEL|HARDWARE|HARDWARE|ОБЛАДНАННЯ|हार्डवेयर|実機|硬件|جهاز حقيقي
Unbekannte GPU|Unknown GPU|GPU inconnu|GPU desconocida|GPU desconhecida|Невідомий GPU|अज्ञात GPU|不明な GPU|未知 GPU|معالج رسومات غير معروف
PCI-Bus {bus}|PCI bus {bus}|Bus PCI {bus}|Bus PCI {bus}|Barramento PCI {bus}|Шина PCI {bus}|PCI बस {bus}|PCI バス {bus}|PCI 总线 {bus}|ناقل PCI {bus}
Timing {timing}|Timing {timing}|Latence {timing}|Temporización {timing}|Temporização {timing}|Таймінг {timing}|टाइमिंग {timing}|タイミング {timing}|时序 {timing}|التوقيت {timing}
Spannungsversatz|Voltage offset|Décalage de tension|Ajuste de voltaje|Ajuste de tensão|Зсув напруги|वोल्टेज ऑफ़सेट|電圧オフセット|电压偏移|إزاحة الجهد
Taktversatz|Clock offset|Décalage de fréquence|Ajuste de reloj|Ajuste de clock|Зсув частоти|क्लॉक ऑफ़सेट|クロックオフセット|频率偏移|إزاحة التردد
Max. GPU-Takt|Max GPU clock|Fréq. GPU max.|Reloj GPU máx.|Clock GPU máx.|Макс. частота GPU|अधिकतम GPU क्लॉक|最大 GPU クロック|GPU 最高频率|أقصى تردد للمعالج
Power-Limit|Power limit|Limite de puissance|Límite de potencia|Limite de potência|Ліміт потужності|पावर सीमा|電力制限|功耗上限|حد الطاقة
Parameter|Setting|Paramètre|Parámetro|Parâmetro|Параметр|सेटिंग|設定項目|参数|الإعداد
Aktuell|Current|Actuel|Actual|Atual|Поточне|वर्तमान|現在値|当前|الحالي
Vorschlag|Suggested|Proposé|Sugerido|Sugerido|Пропозиція|सुझाव|提案値|建议|المقترح
Ganze Zahl eingeben.|Enter a whole number.|Entrez un entier.|Introduce un número entero.|Digite um número inteiro.|Введіть ціле число.|पूर्ण संख्या लिखें।|整数を入力してください。|请输入整数。|أدخل عددًا صحيحًا.
Lüfterkurve|Fan curve|Courbe de ventilation|Curva del ventilador|Curva da ventoinha|Крива вентилятора|पंखे का कर्व|ファン曲線|风扇曲线|منحنى المروحة
Lüfterkurve bearbeiten|Edit fan curve|Modifier la courbe|Editar curva del ventilador|Editar curva da ventoinha|Змінити криву вентилятора|पंखे का कर्व बदलें|ファン曲線を編集|编辑风扇曲线|تعديل منحنى المروحة
Lüfterkurve geändert|Fan curve edited|Courbe modifiée|Curva modificada|Curva alterada|Криву змінено|पंखे का कर्व बदला गया|ファン曲線を変更済み|风扇曲线已修改|عُدّل منحنى المروحة
Entwurf verwerfen|Discard draft|Abandonner|Descartar borrador|Descartar rascunho|Відкинути чернетку|ड्राफ़्ट हटाएँ|下書きを破棄|放弃草稿|تجاهل المسودة
Zum Entwurf|Add to draft|Ajouter au brouillon|Añadir al borrador|Adicionar ao rascunho|До чернетки|ड्राफ़्ट में जोड़ें|下書きに追加|添加至草稿|إضافة إلى المسودة
Entwurf ersetzen|Replace draft|Remplacer le brouillon|Reemplazar borrador|Substituir rascunho|Замінити чернетку|ड्राफ़्ट बदलें|下書きを置換|替换草稿|استبدال المسودة
Nur prüfen|Test only|Tester|Solo probar|Só testar|Лише перевірка|केवल जाँचें|テストのみ|仅测试|اختبار فقط
Prüfen & aktivieren|Test & apply|Tester et appliquer|Probar y aplicar|Testar e aplicar|Перевірити й увімкнути|जाँचें और लागू करें|テストして適用|测试并应用|اختبار وتطبيق
Lokale Profile|Local profiles|Profils locaux|Perfiles locales|Perfis locais|Локальні профілі|स्थानीय प्रोफ़ाइल|ローカルプロファイル|本地配置|ملفات محلية
Profil importieren …|Import profile …|Importer un profil …|Importar perfil …|Importar perfil …|Імпортувати профіль …|प्रोफ़ाइल आयात करें …|プロファイルを読み込む …|导入配置 …|استيراد ملف …
Feintuning exportieren …|Export settings …|Exporter les réglages …|Exportar ajustes …|Exportar ajustes …|Експортувати параметри …|सेटिंग निर्यात करें …|調整値を書き出す …|导出微调设置 …|تصدير الإعدادات …
Werkseinstellungen|Factory defaults|Réglages d’usine|Valores de fábrica|Padrões de fábrica|Заводські параметри|फ़ैक्टरी सेटिंग|出荷時設定|出厂设置|إعدادات المصنع
Alle Dateien|All files|Tous les fichiers|Todos los archivos|Todos os arquivos|Усі файли|सभी फ़ाइलें|すべてのファイル|所有文件|كل الملفات
Verbinden|Connecting|Connexion|Conectando|Conectando|Підключення|जोड़ रहे हैं|接続中|连接中|جارٍ الاتصال
Grafikkarte und Treiber werden geprüft …|Checking graphics card and driver …|Vérification de la carte et du pilote …|Comprobando la tarjeta y el controlador …|Verificando a placa e o driver …|Перевірка відеокарти й драйвера …|कार्ड और ड्राइवर की जाँच हो रही है …|GPU とドライバーを確認中 …|正在检查显卡和驱动 …|جارٍ فحص البطاقة وبرنامج التشغيل …
Abbrechen|Cancel|Annuler|Cancelar|Cancelar|Скасувати|रद्द करें|キャンセル|取消|إلغاء
Wiederherstellen|Restore|Restaurer|Restaurar|Restaurar|Відновити|बहाल करें|復元|恢复|استعادة
Keine GPU verbunden|No GPU connected|Aucun GPU connecté|No hay GPU conectada|Nenhuma GPU conectada|GPU не підключено|GPU नहीं जुड़ा|GPU 未接続|未连接 GPU|لا يوجد معالج رسومات متصل
Nur Messwerte|Monitoring only|Mesures seules|Solo mediciones|Só medições|Лише показники|केवल माप|測定のみ|仅监测|قياسات فقط
Suche nicht verfügbar|Search unavailable|Recherche indisponible|Búsqueda no disponible|Busca indisponível|Пошук недоступний|खोज उपलब्ध नहीं|探索は利用できません|无法搜索|البحث غير متاح
Keine Suchparameter|No settings available|Aucun réglage|Sin ajustes disponibles|Sem ajustes disponíveis|Немає параметрів|कोई सेटिंग उपलब्ध नहीं|設定項目なし|无可调参数|لا توجد إعدادات
Teilsuche|Partial search|Recherche partielle|Búsqueda parcial|Busca parcial|Частковий пошук|आंशिक खोज|一部の項目を探索|部分搜索|بحث جزئي
Teilsuche starten|Start partial search|Recherche partielle|Iniciar búsqueda parcial|Iniciar busca parcial|Почати частковий пошук|आंशिक खोज शुरू करें|一部の探索を開始|开始部分搜索|بدء البحث الجزئي
Sweet Spot finden|Find your sweet spot|Trouver le réglage optimal|Encuentra el ajuste ideal|Encontre o ajuste ideal|Знайдіть оптимальні параметри|सबसे अच्छे मान ढूँढें|最適値を見つける|查找最佳设置|العثور على الإعداد الأمثل
Sweet Spot suchen|Find sweet spot|Chercher le réglage idéal|Buscar ajuste ideal|Buscar ajuste ideal|Знайти оптимальні значення|सर्वोत्तम मान खोजें|最適値を探索|搜索最佳设置|البحث عن الإعداد الأمثل
Ergebnis im Feintuning öffnen|Open result in fine-tuning|Ajuster le résultat|Ajustar el resultado|Ajustar o resultado|Перейти до налаштувань|परिणाम समायोजित करें|微調整で結果を開く|在微调中打开结果|ضبط النتيجة يدويًا
Eingabe prüfen|Check input|Vérifiez la saisie|Revisar valores|Verifique os valores|Перевірте дані|मान जाँचें|入力内容を確認|检查输入|تحقق من القيم
GPU-Einstellungen ändern|Change GPU settings|Modifier le GPU|Cambiar ajustes de GPU|Alterar ajustes da GPU|Змінити параметри GPU|GPU सेटिंग बदलें|GPU 設定を変更|更改 GPU 设置|تغيير إعدادات المعالج
In Arbeit|Working|En cours|En curso|Em andamento|Виконується|कार्य जारी है|処理中|处理中|قيد التنفيذ
Auftrag wird vorbereitet …|Preparing task …|Préparation …|Preparando tarea …|Preparando tarefa …|Підготовка …|कार्य तैयार हो रहा है …|準備中 …|正在准备任务 …|جارٍ تحضير المهمة …
Auftrag nicht angenommen|Task declined|Tâche refusée|Tarea rechazada|Tarefa recusada|Завдання відхилено|कार्य अस्वीकृत|開始できません|任务未接受|رُفضت المهمة
Abbruch angefordert|Cancellation requested|Annulation demandée|Cancelación solicitada|Cancelamento solicitado|Запит на скасування|रद्द करने का अनुरोध भेजा|キャンセルを要求しました|已请求取消|طُلب الإلغاء
Beenden|Closing|Fermeture|Cerrando|Encerrando|Закриття|बंद हो रहा है|終了中|正在关闭|جارٍ الإغلاق
Sitzungsprofil aktiv|Session profile active|Profil de session actif|Perfil de sesión activo|Perfil da sessão ativo|Профіль сеансу активний|सत्र की प्रोफ़ाइल सक्रिय|セッション設定が有効|会话配置已启用|ملف الجلسة نشط
Wiederherstellung offen|Restore pending|Restauration en attente|Restauración pendiente|Restauração pendente|Очікує відновлення|बहाली बाकी है|復元が必要|待恢复|الاستعادة معلّقة
Bereit|Ready|Prêt|Listo|Pronto|Готово|तैयार|準備完了|就绪|جاهز
Auftrag beendet.|Task finished.|Tâche terminée.|Tarea finalizada.|Tarefa concluída.|Завдання завершено.|कार्य पूरा हुआ।|処理完了。|任务已结束。|انتهت المهمة.
Wiederhergestellt|Restored|Restauré|Restaurado|Restaurado|Відновлено|बहाल|復元済み|已恢复|تمت الاستعادة
Abgeschlossen|Complete|Terminé|Completado|Concluído|Завершено|पूर्ण|完了|已完成|اكتمل
Fehler|Error|Erreur|Error|Erro|Помилка|त्रुटि|エラー|错误|خطأ
Wiederherstellung prüfen|Check restoration|Vérifier la restauration|Revisar la restauración|Verificar restauração|Перевірити відновлення|बहाली जाँचें|復元を確認|检查恢复结果|تحقق من الاستعادة
"""

INSERT INTO app_role (code, name) VALUES
    ('OPERATOR',   'Оператор'),
    ('ADMIN',      'Администратор'),
    ('RESEARCHER', 'Исследователь');

INSERT INTO vehicle_type (code, name, sumo_vclass) VALUES
    ('CAR',        'Легковой автомобиль', 'passenger'),
    ('TRUCK',      'Грузовой автомобиль', 'truck'),
    ('BUS',        'Автобус',             'bus'),
    ('MOTORCYCLE', 'Мотоцикл',            'motorcycle'),
    ('BICYCLE',    'Велосипед',           'bicycle'),
    ('EMERGENCY',  'Спецтранспорт',       'emergency');

INSERT INTO movement_type (code, name, sumo_dir) VALUES
    ('STRAIGHT', 'Прямо',     's'),
    ('LEFT',     'Налево',    'l'),
    ('RIGHT',    'Направо',   'r'),
    ('U_TURN',   'Разворот',  't');

INSERT INTO lane_type (code, name) VALUES
    ('GENERAL', 'Общая полоса'),
    ('BUS',     'Автобусная полоса'),
    ('BICYCLE', 'Велосипедная полоса');

INSERT INTO intersection_type (code, name, approach_count) VALUES
    ('CROSS',      'Крестообразный', 4),
    ('T_JUNCTION', 'Т-образный',     3);

INSERT INTO signal_group_kind (code, name) VALUES
    ('VEHICLE',    'Транспортная'),
    ('PEDESTRIAN', 'Пешеходная'),
    ('BICYCLE',    'Велосипедная');

INSERT INTO control_state (code, name) VALUES
    ('CLASSIC',          'Классический режим'),
    ('DECISION_SUPPORT', 'Режим поддержки принятия решений'),
    ('AUTOMATED',        'Автоматизированный режим'),
    ('MANUAL',           'Ручное управление');

INSERT INTO control_method (code, name) VALUES
    ('CLASSIC', 'Классическая программа регулирования'),
    ('ASCT',    'ASCT'),
    ('DQL',     'Deep Q-Learning'),
    ('MANUAL',  'Команда оператора');

INSERT INTO arbitration_rule (code, name) VALUES
    ('DQL_WITH_ASCT_OFFSET', 'Фазы DQL со сдвигами ASCT'),
    ('ASCT_RULES',           'Правила ASCT'),
    ('CLASSIC_FALLBACK',     'Классическая программа'),
    ('OPERATOR_COMMAND',     'Команда оператора');

INSERT INTO decision_status (code, name) VALUES
    ('CREATED',                'Сформировано'),
    ('REJECTED_BY_VALIDATION', 'Отклонено проверкой допустимости'),
    ('AWAITING_CONFIRMATION',  'Ожидает подтверждения оператором'),
    ('CONFIRMED',              'Подтверждено оператором'),
    ('REJECTED_BY_OPERATOR',   'Отклонено оператором'),
    ('CANCELLED',              'Отменено'),
    ('SENT',                   'Передано контроллеру');

INSERT INTO validation_check (code, name) VALUES
    ('TIMING',        'Временные параметры'),
    ('TOPOLOGY',      'Сочетание направлений и промежуточные такты'),
    ('APPLICABILITY', 'Эксплуатационная применимость');

INSERT INTO command_status (code, name) VALUES
    ('SENT',      'Передана'),
    ('EXECUTED',  'Исполнена'),
    ('FAILED',    'Не исполнена'),
    ('TIMED_OUT', 'Истёк срок действия');

INSERT INTO event_type (code, name, severity) VALUES
    ('LOGIN_SUCCESS',        'Успешный вход',                                  'INFO'),
    ('LOGIN_FAILED',         'Неудачная попытка входа',                        'WARNING'),
    ('USER_CHANGED',         'Изменение учётной записи',                       'INFO'),
    ('PARAMETER_CHANGED',    'Изменение параметров',                           'INFO'),
    ('STATE_CHANGED',        'Смена состояния объекта',                        'INFO'),
    ('DECISION_APPLIED',     'Применено решение в автоматизированном режиме',  'INFO'),
    ('DECISION_REJECTED',    'Решение отклонено',                              'WARNING'),
    ('DATA_UNRELIABLE',      'Недостоверные данные наблюдения',                'WARNING'),
    ('SOURCE_FAILURE',       'Отказ источника наблюдений',                     'CRITICAL'),
    ('CONTROLLER_LINK_LOST', 'Потеря связи с контроллером',                    'CRITICAL'),
    ('FALLBACK_TO_CLASSIC',  'Переход на классический режим',                  'CRITICAL'),
    ('INCIDENT_SUSPECTED',   'Подозрение на происшествие',                     'WARNING'),
    ('PROCESS_FAILURE',      'Сбой процесса серверной части',                  'CRITICAL'),
    ('SIMULATION_FINISHED',  'Завершён запуск моделирования',                  'INFO');

INSERT INTO incident_kind (code, name) VALUES
    ('SUSPECTED_ACCIDENT', 'Подозрение на ДТП'),
    ('LANE_BLOCKED',       'Блокировка полосы'),
    ('CONGESTION',         'Затор'),
    ('STOPPED_VEHICLE',    'Остановившееся транспортное средство');

INSERT INTO device_kind (code, name, category) VALUES
    ('SUMO_SOURCE',      'Эмулятор наблюдений SUMO',  'SOURCE'),
    ('CAMERA',           'Камера видеонаблюдения',    'SOURCE'),
    ('RADAR',            'Радар',                     'SOURCE'),
    ('DETECTOR',         'Детектор транспорта',       'SOURCE'),
    ('SUMO_CONTROLLER',  'Эмулятор контроллера SUMO', 'CONTROLLER'),
    ('FIELD_CONTROLLER', 'Дорожный контроллер',       'CONTROLLER');

INSERT INTO run_kind (code, name) VALUES
    ('TRAINING',   'Обучение'),
    ('EVALUATION', 'Оценка');

INSERT INTO run_status (code, name) VALUES
    ('QUEUED',    'В очереди'),
    ('RUNNING',   'Выполняется'),
    ('COMPLETED', 'Завершён'),
    ('FAILED',    'Ошибка'),
    ('CANCELLED', 'Отменён');

INSERT INTO metric_type (code, name, unit) VALUES
    ('AVG_WAIT_S',     'Среднее время ожидания',       'с'),
    ('TOTAL_WAIT_S',   'Суммарное время ожидания',     'с'),
    ('AVG_QUEUE_M',    'Средняя длина очереди',        'м'),
    ('MAX_QUEUE_M',    'Максимальная длина очереди',   'м'),
    ('MEAN_SPEED_KMH', 'Средняя скорость потока',      'км/ч'),
    ('THROUGHPUT',     'Число пропущенных ТС',         'ТС');

INSERT INTO state_change_reason (code, name) VALUES
    ('ADMIN_SET',         'Режим установлен администратором'),
    ('ADMIN_ADMISSION',   'Допуск к автоматизированному режиму'),
    ('ADMIN_REVOCATION',  'Допуск отозван администратором'),
    ('OPERATOR_TAKEOVER', 'Перехват управления оператором'),
    ('OPERATOR_RETURN',   'Возврат после ручного управления'),
    ('DATA_FAILURE',      'Отказ или недостоверность данных'),
    ('LINK_LOST',         'Потеря связи с контроллером');
CREATE TABLE app_role (
    app_role_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code         varchar(32)  NOT NULL UNIQUE,
    name         varchar(100) NOT NULL
);

CREATE TABLE vehicle_type (
    vehicle_type_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code             varchar(32)  NOT NULL UNIQUE,
    name             varchar(100) NOT NULL,
    sumo_vclass      varchar(32)  NOT NULL
);

CREATE TABLE movement_type (
    movement_type_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code              varchar(32)  NOT NULL UNIQUE,
    name              varchar(100) NOT NULL,
    sumo_dir          char(1)      NOT NULL
);

CREATE TABLE lane_type (
    lane_type_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code          varchar(32)  NOT NULL UNIQUE,
    name          varchar(100) NOT NULL
);

CREATE TABLE intersection_type (
    intersection_type_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code                  varchar(32)  NOT NULL UNIQUE,
    name                  varchar(100) NOT NULL,
    approach_count        smallint     NOT NULL CHECK (approach_count BETWEEN 3 AND 6)
);

CREATE TABLE signal_group_kind (
    signal_group_kind_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code                  varchar(32)  NOT NULL UNIQUE,
    name                  varchar(100) NOT NULL
);

CREATE TABLE control_state (
    control_state_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code              varchar(32)  NOT NULL UNIQUE,
    name              varchar(100) NOT NULL
);

CREATE TABLE control_method (
    control_method_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code               varchar(32)  NOT NULL UNIQUE,
    name               varchar(100) NOT NULL
);

CREATE TABLE arbitration_rule (
    arbitration_rule_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code                 varchar(32)  NOT NULL UNIQUE,
    name                 varchar(100) NOT NULL
);

CREATE TABLE decision_status (
    decision_status_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code                varchar(32)  NOT NULL UNIQUE,
    name                varchar(100) NOT NULL
);

CREATE TABLE validation_check (
    validation_check_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code                 varchar(32)  NOT NULL UNIQUE,
    name                 varchar(100) NOT NULL
);

CREATE TABLE command_status (
    command_status_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code               varchar(32)  NOT NULL UNIQUE,
    name               varchar(100) NOT NULL
);

CREATE TABLE event_type (
    event_type_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code           varchar(32)  NOT NULL UNIQUE,
    name           varchar(100) NOT NULL,
    severity       varchar(8)   NOT NULL CHECK (severity IN ('INFO', 'WARNING', 'CRITICAL'))
);

CREATE TABLE incident_kind (
    incident_kind_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code              varchar(32)  NOT NULL UNIQUE,
    name              varchar(100) NOT NULL
);

CREATE TABLE device_kind (
    device_kind_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code            varchar(32)  NOT NULL UNIQUE,
    name            varchar(100) NOT NULL,
    category        varchar(12)  NOT NULL CHECK (category IN ('SOURCE', 'CONTROLLER'))
);

CREATE TABLE run_kind (
    run_kind_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code         varchar(32)  NOT NULL UNIQUE,
    name         varchar(100) NOT NULL
);

CREATE TABLE run_status (
    run_status_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code           varchar(32)  NOT NULL UNIQUE,
    name           varchar(100) NOT NULL
);

CREATE TABLE metric_type (
    metric_type_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code            varchar(32)  NOT NULL UNIQUE,
    name            varchar(100) NOT NULL,
    unit            varchar(16)  NOT NULL
);

CREATE TABLE state_change_reason (
    state_change_reason_id  smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code                    varchar(32)  NOT NULL UNIQUE,
    name                    varchar(100) NOT NULL
);

CREATE TABLE app_user (
    app_user_id    integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    login          varchar(64)  NOT NULL UNIQUE,
    password_hash  varchar(255) NOT NULL,
    full_name      varchar(150) NOT NULL,
    is_blocked     boolean      NOT NULL DEFAULT false,
    created_at     timestamptz  NOT NULL DEFAULT now(),
    last_login_at  timestamptz
);

CREATE TABLE user_role (
    app_user_id  integer  NOT NULL REFERENCES app_user (app_user_id) ON DELETE CASCADE,
    app_role_id  smallint NOT NULL REFERENCES app_role (app_role_id),
    PRIMARY KEY (app_user_id, app_role_id)
);

CREATE TABLE system_parameter (
    parameter_code  varchar(64)  PRIMARY KEY,
    parameter_value text         NOT NULL,
    unit            varchar(16),
    description     varchar(200) NOT NULL,
    updated_at      timestamptz  NOT NULL DEFAULT now(),
    updated_by      integer REFERENCES app_user (app_user_id)
);

CREATE TABLE road_network (
    road_network_id  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name             varchar(100) NOT NULL UNIQUE,
    description      text,
    sumo_net_file    varchar(260),
    created_at       timestamptz  NOT NULL DEFAULT now()
);

CREATE TABLE traffic_complex (
    traffic_complex_id  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    road_network_id     integer      NOT NULL REFERENCES road_network (road_network_id),
    name                varchar(100) NOT NULL,
    description         text,
    UNIQUE (road_network_id, name)
);

CREATE TABLE intersection (
    intersection_id       integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    road_network_id       integer      NOT NULL REFERENCES road_network (road_network_id),
    intersection_type_id  smallint     NOT NULL REFERENCES intersection_type (intersection_type_id),
    name                  varchar(100) NOT NULL,
    address               varchar(200),
    latitude              numeric(9,6),
    longitude             numeric(9,6),
    sumo_node_id          varchar(64),
    UNIQUE (road_network_id, name),
    CHECK (latitude BETWEEN -90 AND 90),
    CHECK (longitude BETWEEN -180 AND 180)
);

CREATE TABLE traffic_object (
    traffic_object_id   integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    intersection_id     integer      NOT NULL UNIQUE REFERENCES intersection (intersection_id),
    traffic_complex_id  integer REFERENCES traffic_complex (traffic_complex_id),
    name                varchar(100) NOT NULL,
    is_controllable     boolean      NOT NULL DEFAULT false,
    sumo_tls_id         varchar(64),
    created_at          timestamptz  NOT NULL DEFAULT now()
);

CREATE TABLE object_link (
    object_link_id        integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    from_object_id        integer      NOT NULL REFERENCES traffic_object (traffic_object_id),
    to_object_id          integer      NOT NULL REFERENCES traffic_object (traffic_object_id),
    length_m              numeric(7,1) NOT NULL CHECK (length_m > 0),
    free_flow_speed_kmh   smallint     NOT NULL CHECK (free_flow_speed_kmh > 0),
    UNIQUE (from_object_id, to_object_id),
    CHECK (from_object_id <> to_object_id)
);

CREATE TABLE road_controller (
    road_controller_id  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    traffic_object_id   integer  NOT NULL UNIQUE REFERENCES traffic_object (traffic_object_id),
    device_kind_id      smallint NOT NULL REFERENCES device_kind (device_kind_id),
    endpoint            varchar(200),
    command_ttl_s       integer  NOT NULL CHECK (command_ttl_s > 0)
);

CREATE TABLE observation_source (
    observation_source_id  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    traffic_object_id      integer      NOT NULL REFERENCES traffic_object (traffic_object_id),
    device_kind_id         smallint     NOT NULL REFERENCES device_kind (device_kind_id),
    name                   varchar(100) NOT NULL,
    endpoint               varchar(200),
    is_active              boolean      NOT NULL DEFAULT true,
    UNIQUE (traffic_object_id, name)
);

CREATE TABLE approach (
    approach_id         integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    intersection_id     integer      NOT NULL REFERENCES intersection (intersection_id),
    approach_no         smallint     NOT NULL CHECK (approach_no > 0),
    street_name         varchar(120),
    heading_deg         smallint CHECK (heading_deg BETWEEN 0 AND 359),
    monitored_length_m  numeric(6,1) NOT NULL CHECK (monitored_length_m > 0),
    speed_limit_kmh     smallint     NOT NULL CHECK (speed_limit_kmh > 0),
    sumo_edge_id        varchar(64),
    UNIQUE (intersection_id, approach_no)
);

CREATE TABLE lane (
    lane_id                integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    approach_id            integer  NOT NULL REFERENCES approach (approach_id),
    lane_no                smallint NOT NULL CHECK (lane_no > 0),
    lane_type_id           smallint NOT NULL REFERENCES lane_type (lane_type_id),
    width_m                numeric(3,1) CHECK (width_m > 0),
    observation_source_id  integer REFERENCES observation_source (observation_source_id),
    sumo_lane_id           varchar(64),
    UNIQUE (approach_id, lane_no)
);

CREATE TABLE signal_group (
    signal_group_id       integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    traffic_object_id     integer      NOT NULL REFERENCES traffic_object (traffic_object_id),
    signal_group_kind_id  smallint     NOT NULL REFERENCES signal_group_kind (signal_group_kind_id),
    code                  varchar(16)  NOT NULL,
    name                  varchar(100),
    approach_id           integer REFERENCES approach (approach_id),
    UNIQUE (traffic_object_id, code)
);

CREATE TABLE lane_movement (
    lane_id           integer  NOT NULL REFERENCES lane (lane_id),
    movement_type_id  smallint NOT NULL REFERENCES movement_type (movement_type_id),
    to_approach_id    integer  REFERENCES approach (approach_id),
    signal_group_id   integer  NOT NULL REFERENCES signal_group (signal_group_id),
    PRIMARY KEY (lane_id, movement_type_id)
);

CREATE TABLE safety_limit (
    traffic_object_id      integer PRIMARY KEY REFERENCES traffic_object (traffic_object_id),
    max_wait_s             integer      NOT NULL DEFAULT 120 CHECK (max_wait_s > 0),
    min_cycle_s            integer      NOT NULL CHECK (min_cycle_s > 0),
    max_cycle_s            integer      NOT NULL,
    max_observation_age_s  integer      NOT NULL CHECK (max_observation_age_s > 0),
    min_data_confidence    numeric(3,2) NOT NULL CHECK (min_data_confidence BETWEEN 0 AND 1),
    CHECK (min_cycle_s <= max_cycle_s)
);

CREATE TABLE signal_program (
    signal_program_id  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    traffic_object_id  integer      NOT NULL REFERENCES traffic_object (traffic_object_id),
    name               varchar(100) NOT NULL,
    is_fallback        boolean      NOT NULL DEFAULT false,
    UNIQUE (traffic_object_id, name)
);

CREATE TABLE phase (
    phase_id           integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    signal_program_id  integer     NOT NULL REFERENCES signal_program (signal_program_id) ON DELETE CASCADE,
    phase_no           smallint    NOT NULL CHECK (phase_no > 0),
    name               varchar(100),
    min_green_s        integer     NOT NULL CHECK (min_green_s > 0),
    default_green_s    integer     NOT NULL,
    max_green_s        integer     NOT NULL,
    yellow_s           integer     NOT NULL CHECK (yellow_s > 0),
    all_red_s          integer     NOT NULL CHECK (all_red_s >= 0),
    UNIQUE (signal_program_id, phase_no),
    CHECK (min_green_s <= default_green_s AND default_green_s <= max_green_s)
);

CREATE TABLE phase_signal_group (
    phase_id         integer NOT NULL REFERENCES phase (phase_id) ON DELETE CASCADE,
    signal_group_id  integer NOT NULL REFERENCES signal_group (signal_group_id),
    PRIMARY KEY (phase_id, signal_group_id)
);

CREATE TABLE operator_assignment (
    app_user_id        integer NOT NULL REFERENCES app_user (app_user_id) ON DELETE CASCADE,
    traffic_object_id  integer NOT NULL REFERENCES traffic_object (traffic_object_id),
    assigned_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (app_user_id, traffic_object_id)
);

CREATE TABLE sumo_scenario (
    sumo_scenario_id  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    road_network_id   integer      NOT NULL REFERENCES road_network (road_network_id),
    name              varchar(100) NOT NULL UNIQUE,
    description       text,
    route_file        varchar(260),
    duration_s        integer      NOT NULL CHECK (duration_s > 0),
    step_length_s     numeric(3,2) NOT NULL CHECK (step_length_s > 0),
    random_seed       integer      NOT NULL,
    created_by        integer REFERENCES app_user (app_user_id),
    created_at        timestamptz  NOT NULL DEFAULT now()
);

CREATE TABLE scenario_flow (
    scenario_flow_id  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sumo_scenario_id  integer  NOT NULL REFERENCES sumo_scenario (sumo_scenario_id) ON DELETE CASCADE,
    from_approach_id  integer  NOT NULL REFERENCES approach (approach_id),
    to_approach_id    integer  NOT NULL REFERENCES approach (approach_id),
    vehicle_type_id   smallint NOT NULL REFERENCES vehicle_type (vehicle_type_id),
    begin_s           integer  NOT NULL CHECK (begin_s >= 0),
    end_s             integer  NOT NULL,
    vehicles_per_hour integer  NOT NULL CHECK (vehicles_per_hour >= 0),
    CHECK (begin_s < end_s)
);

CREATE TABLE scenario_disturbance (
    scenario_disturbance_id  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sumo_scenario_id         integer  NOT NULL REFERENCES sumo_scenario (sumo_scenario_id) ON DELETE CASCADE,
    lane_id                  integer  NOT NULL REFERENCES lane (lane_id),
    incident_kind_id         smallint NOT NULL REFERENCES incident_kind (incident_kind_id),
    begin_s                  integer  NOT NULL CHECK (begin_s >= 0),
    end_s                    integer  NOT NULL,
    CHECK (begin_s < end_s)
);

CREATE TABLE ml_model (
    ml_model_id           integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name                  varchar(100) NOT NULL,
    version               integer      NOT NULL CHECK (version > 0),
    intersection_type_id  smallint     NOT NULL REFERENCES intersection_type (intersection_type_id),
    state_dim             integer      NOT NULL CHECK (state_dim > 0),
    action_dim            integer      NOT NULL CHECK (action_dim > 0),
    file_path             varchar(260) NOT NULL,
    hyperparameters       jsonb,
    created_at            timestamptz  NOT NULL DEFAULT now(),
    UNIQUE (name, version)
);

CREATE TABLE experiment_run (
    experiment_run_id  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sumo_scenario_id   integer  NOT NULL REFERENCES sumo_scenario (sumo_scenario_id),
    run_kind_id        smallint NOT NULL REFERENCES run_kind (run_kind_id),
    control_method_id  smallint NOT NULL REFERENCES control_method (control_method_id),
    ml_model_id        integer REFERENCES ml_model (ml_model_id),
    run_status_id      smallint NOT NULL REFERENCES run_status (run_status_id),
    random_seed        integer  NOT NULL,
    started_by         integer  NOT NULL REFERENCES app_user (app_user_id),
    queued_at          timestamptz NOT NULL DEFAULT now(),
    started_at         timestamptz,
    finished_at        timestamptz,
    error_message      varchar(500),
    CHECK (finished_at IS NULL OR started_at IS NULL OR finished_at >= started_at)
);

CREATE TABLE experiment_metric (
    experiment_run_id  integer  NOT NULL REFERENCES experiment_run (experiment_run_id) ON DELETE CASCADE,
    metric_type_id     smallint NOT NULL REFERENCES metric_type (metric_type_id),
    metric_value       numeric(14,4) NOT NULL,
    PRIMARY KEY (experiment_run_id, metric_type_id)
);

CREATE TABLE training_episode (
    experiment_run_id  integer       NOT NULL REFERENCES experiment_run (experiment_run_id) ON DELETE CASCADE,
    episode_no         integer       NOT NULL CHECK (episode_no > 0),
    total_reward       numeric(14,4) NOT NULL,
    avg_wait_s         numeric(10,3),
    epsilon            numeric(5,4)  CHECK (epsilon BETWEEN 0 AND 1),
    PRIMARY KEY (experiment_run_id, episode_no)
);

CREATE TABLE object_state (
    traffic_object_id  integer  PRIMARY KEY REFERENCES traffic_object (traffic_object_id),
    control_state_id   smallint NOT NULL REFERENCES control_state (control_state_id),
    changed_at         timestamptz NOT NULL DEFAULT now(),
    changed_by         integer REFERENCES app_user (app_user_id)
);

CREATE TABLE state_change (
    state_change_id         bigint   GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    traffic_object_id       integer  NOT NULL REFERENCES traffic_object (traffic_object_id),
    from_state_id           smallint NOT NULL REFERENCES control_state (control_state_id),
    to_state_id             smallint NOT NULL REFERENCES control_state (control_state_id),
    state_change_reason_id  smallint NOT NULL REFERENCES state_change_reason (state_change_reason_id),
    app_user_id             integer  REFERENCES app_user (app_user_id),
    changed_at              timestamptz NOT NULL DEFAULT now(),
    note                    varchar(300),
    CHECK (from_state_id <> to_state_id)
);

CREATE TABLE mode_admission (
    mode_admission_id  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    traffic_object_id  integer NOT NULL REFERENCES traffic_object (traffic_object_id),
    admitted_by        integer NOT NULL REFERENCES app_user (app_user_id),
    admitted_at        timestamptz NOT NULL DEFAULT now(),
    basis_run_id       integer NOT NULL REFERENCES experiment_run (experiment_run_id),
    revoked_at         timestamptz,
    revoked_by         integer REFERENCES app_user (app_user_id),
    CHECK ((revoked_at IS NULL) = (revoked_by IS NULL))
);

CREATE TABLE lane_measurement (
    lane_id          integer       NOT NULL REFERENCES lane (lane_id),
    observed_at      timestamptz   NOT NULL,
    vehicle_count    integer       NOT NULL CHECK (vehicle_count >= 0),
    queued_vehicles  integer       NOT NULL CHECK (queued_vehicles >= 0),
    queue_length_m   numeric(7,1)  NOT NULL CHECK (queue_length_m >= 0),
    mean_speed_kmh   numeric(5,1)  CHECK (mean_speed_kmh >= 0),
    density_veh_km   numeric(6,1)  CHECK (density_veh_km >= 0),
    mean_wait_s      numeric(7,1)  NOT NULL CHECK (mean_wait_s >= 0),
    is_congested     boolean       NOT NULL,
    data_confidence  numeric(3,2)  NOT NULL CHECK (data_confidence BETWEEN 0 AND 1),
    PRIMARY KEY (lane_id, observed_at)
) PARTITION BY RANGE (observed_at);

CREATE TABLE lane_measurement_mix (
    lane_id          integer     NOT NULL REFERENCES lane (lane_id),
    observed_at      timestamptz NOT NULL,
    vehicle_type_id  smallint    NOT NULL REFERENCES vehicle_type (vehicle_type_id),
    vehicle_count    integer     NOT NULL CHECK (vehicle_count >= 0),
    PRIMARY KEY (lane_id, observed_at, vehicle_type_id)
) PARTITION BY RANGE (observed_at);

CREATE TABLE control_decision (
    control_decision_id  bigint   GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    traffic_object_id    integer  NOT NULL REFERENCES traffic_object (traffic_object_id),
    observed_at          timestamptz,
    created_at           timestamptz NOT NULL DEFAULT now(),
    control_method_id    smallint NOT NULL REFERENCES control_method (control_method_id),
    arbitration_rule_id  smallint NOT NULL REFERENCES arbitration_rule (arbitration_rule_id),
    decision_status_id   smallint NOT NULL REFERENCES decision_status (decision_status_id),
    offset_s             integer,
    decided_by           integer  REFERENCES app_user (app_user_id),
    decided_at           timestamptz,
    reject_reason        varchar(300),
    CHECK (decided_by IS NULL OR decided_at IS NOT NULL)
);

CREATE TABLE decision_phase (
    control_decision_id  bigint   NOT NULL REFERENCES control_decision (control_decision_id) ON DELETE CASCADE,
    sequence_no          smallint NOT NULL CHECK (sequence_no > 0),
    phase_id             integer  NOT NULL REFERENCES phase (phase_id),
    green_s              integer  NOT NULL CHECK (green_s > 0),
    PRIMARY KEY (control_decision_id, sequence_no),
    UNIQUE (control_decision_id, phase_id)
);

CREATE TABLE decision_validation (
    control_decision_id  bigint   NOT NULL REFERENCES control_decision (control_decision_id) ON DELETE CASCADE,
    validation_check_id  smallint NOT NULL REFERENCES validation_check (validation_check_id),
    passed               boolean  NOT NULL,
    is_blocking          boolean  NOT NULL DEFAULT true,
    details              varchar(300),
    PRIMARY KEY (control_decision_id, validation_check_id)
);

CREATE TABLE controller_command (
    controller_command_id  bigint  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    control_decision_id    bigint  NOT NULL UNIQUE REFERENCES control_decision (control_decision_id),
    road_controller_id     integer NOT NULL REFERENCES road_controller (road_controller_id),
    command_status_id      smallint NOT NULL REFERENCES command_status (command_status_id),
    sent_at                timestamptz NOT NULL DEFAULT now(),
    valid_until            timestamptz NOT NULL,
    executed_at            timestamptz,
    result_message         varchar(300),
    CHECK (valid_until > sent_at)
);

CREATE TABLE incident (
    incident_id        bigint   GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    traffic_object_id  integer  NOT NULL REFERENCES traffic_object (traffic_object_id),
    lane_id            integer  REFERENCES lane (lane_id),
    incident_kind_id   smallint NOT NULL REFERENCES incident_kind (incident_kind_id),
    detected_at        timestamptz NOT NULL DEFAULT now(),
    description        varchar(300),
    is_confirmed       boolean,
    resolved_at        timestamptz,
    resolved_by        integer  REFERENCES app_user (app_user_id),
    CHECK ((resolved_at IS NULL) = (resolved_by IS NULL))
);

CREATE TABLE event_log (
    event_log_id         bigint   GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    occurred_at          timestamptz NOT NULL DEFAULT now(),
    event_type_id        smallint NOT NULL REFERENCES event_type (event_type_id),
    traffic_object_id    integer  REFERENCES traffic_object (traffic_object_id),
    app_user_id          integer  REFERENCES app_user (app_user_id),
    control_decision_id  bigint   REFERENCES control_decision (control_decision_id),
    details              varchar(500),
    acknowledged_by      integer  REFERENCES app_user (app_user_id),
    acknowledged_at      timestamptz,
    CHECK ((acknowledged_by IS NULL) = (acknowledged_at IS NULL))
);

CREATE TABLE audit_log (
    audit_log_id    bigint  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    changed_at      timestamptz NOT NULL DEFAULT now(),
    app_user_id     integer NOT NULL REFERENCES app_user (app_user_id),
    entity_name     varchar(64) NOT NULL,
    entity_key      varchar(64) NOT NULL,
    attribute_name  varchar(64) NOT NULL,
    old_value       text,
    new_value       text
);

CREATE UNIQUE INDEX ux_signal_program_fallback ON signal_program (traffic_object_id) WHERE is_fallback;
CREATE UNIQUE INDEX ux_mode_admission_active ON mode_admission (traffic_object_id) WHERE revoked_at IS NULL;
CREATE INDEX ix_traffic_object_complex ON traffic_object (traffic_complex_id);
CREATE INDEX ix_object_link_to ON object_link (to_object_id);
CREATE INDEX ix_lane_source ON lane (observation_source_id);
CREATE INDEX ix_lane_movement_group ON lane_movement (signal_group_id);
CREATE INDEX ix_scenario_flow_scenario ON scenario_flow (sumo_scenario_id);
CREATE INDEX ix_experiment_run_scenario ON experiment_run (sumo_scenario_id, queued_at DESC);
CREATE INDEX ix_state_change_object ON state_change (traffic_object_id, changed_at DESC);
CREATE INDEX ix_control_decision_object ON control_decision (traffic_object_id, created_at DESC);
CREATE INDEX ix_decision_phase_phase ON decision_phase (phase_id);
CREATE INDEX ix_event_log_time ON event_log (occurred_at DESC);
CREATE INDEX ix_event_log_object ON event_log (traffic_object_id, occurred_at DESC);
CREATE INDEX ix_event_log_unack ON event_log (occurred_at) WHERE acknowledged_at IS NULL;
CREATE INDEX ix_incident_open ON incident (traffic_object_id) WHERE resolved_at IS NULL;
CREATE INDEX ix_audit_log_time ON audit_log (changed_at DESC);

CREATE TABLE lane_measurement_default PARTITION OF lane_measurement DEFAULT;
CREATE TABLE lane_measurement_mix_default PARTITION OF lane_measurement_mix DEFAULT;

CREATE FUNCTION create_measurement_partition(p_month date) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    v_from   timestamptz := make_timestamptz(
                 EXTRACT(YEAR FROM p_month)::integer, EXTRACT(MONTH FROM p_month)::integer, 1, 0, 0, 0, 'UTC');
    v_to     timestamptz := ((v_from AT TIME ZONE 'UTC') + INTERVAL '1 month') AT TIME ZONE 'UTC';
    v_suffix text := to_char(v_from AT TIME ZONE 'UTC', 'YYYY_MM');
BEGIN
    EXECUTE format('CREATE TABLE IF NOT EXISTS lane_measurement_%s PARTITION OF lane_measurement FOR VALUES FROM (%L) TO (%L)',
                   v_suffix, v_from, v_to);
    EXECUTE format('CREATE TABLE IF NOT EXISTS lane_measurement_mix_%s PARTITION OF lane_measurement_mix FOR VALUES FROM (%L) TO (%L)',
                   v_suffix, v_from, v_to);
END;
$$;

DO $$
BEGIN
    FOR m IN 0..3 LOOP
        PERFORM create_measurement_partition((current_date + make_interval(months => m))::date);
    END LOOP;
END;
$$;
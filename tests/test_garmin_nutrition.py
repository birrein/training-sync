from training_sync.garmin.nutrition import (
    FoodRequest,
    log_foods,
    parse_food_item,
)


class FakeClient:
    def __init__(self, meals, log, search):
        self.meals = meals
        self.log = log
        self.search = search
        self.history = {}
        self.calls = []
        self.put_calls = []
        self.client = self

    def connectapi(self, path, **kwargs):
        self.calls.append((path, kwargs))
        if path.startswith("/nutrition-service/meals/"):
            return self.meals
        if path.startswith("/nutrition-service/food/logs/"):
            day = path.rsplit("/", 1)[-1]
            if day == "2026-09-30":
                return self.log
            return {"mealDetails": [], "loggedFoodsWithServingSizes": self.history.get(day, [])}
        if path == "/nutrition-service/food/search":
            return self.search
        raise AssertionError(path)

    def put(self, domain, path, **kwargs):
        self.put_calls.append((domain, path, kwargs))
        for item in kwargs["json"]["foodLogItems"]:
            available = [*self.log["loggedFoodsWithServingSizes"], *self.search["results"],
                         *(food for foods in self.history.values() for food in foods)]
            food, content = next(
                (food, serving) for food in available
                if all(food["foodMetaData"][key] == item[key]
                       for key in ("foodId", "source", "regionCode", "languageCode"))
                for serving in food["nutritionContents"] if serving["servingId"] == item["servingId"]
            )
            self.log["mealDetails"][0]["loggedFoods"].append({
                "logId": f"new-{item['foodId']}", "mealId": item["mealId"],
                "mealTime": item["mealTime"], "servingQty": item["servingQty"],
                "foodMetaData": food["foodMetaData"], "nutritionContent": content,
            })
        return {"accepted": True}


def _food(name, food_id, serving_id, unit, units, *, region="CL", language="es"):
    return {
        "foodMetaData": {
            "foodId": food_id,
            "foodName": name,
            "source": "FATSECRET",
            "regionCode": region,
            "languageCode": language,
        },
        "nutritionContents": [{
            "servingId": serving_id,
            "servingUnit": unit,
            "numberOfUnits": units,
            "calories": 91,
            "protein": 6.0,
            "carbs": 16.6,
            "fat": 0.3,
        }],
    }


def _client(*, existing=(), time_range=("16:00:00", "18:00:00")):
    meals = {"meals": [
        {"mealId": 10, "mealName": "LUNCH", "enabled": True,
         "startTime": "12:00:00", "endTime": "14:00:00"},
        {"mealId": 11, "mealName": "SNACKS", "enabled": True,
         "startTime": time_range[0], "endTime": time_range[1]},
    ]}
    log = {"mealDate": "2026-09-30", "mealDetails": [
        {"meal": {"mealId": 11, "mealName": "SNACKS"}, "loggedFoods": list(existing)}
    ], "loggedFoodsWithServingSizes": []}
    return FakeClient(meals, log, {"results": [_food("Porotos Negros", "beans", "b100", "g", 100),
                                               _food("Huevo Duro", "egg", "e1", "grande", 1)]})


def test_parse_item_converts_requested_measure_to_catalog_servings():
    beans = parse_food_item("Porotos Negros=100 g")
    eggs = parse_food_item("Huevo Duro=2 grande")

    assert beans == FoodRequest("Porotos Negros", 100, "g")
    assert eggs == FoodRequest("Huevo Duro", 2, "grande")


def test_food_id_selects_one_of_multiple_exact_catalog_matches():
    client = _client()
    client.search["results"].append(_food("Porotos Negros", "beans2", "b2", "g", 100))

    request = parse_food_item("Porotos Negros@beans2=100 g")
    result = log_foods(client, "2026-09-30", "17:50", [request])

    assert request == FoodRequest("Porotos Negros", 100, "g", "beans2")
    assert result.state == "preview"
    assert result.entries[0]["food_id"] == "beans2"


def test_log_foods_converts_metric_units_and_defaults_to_serving_count():
    client = _client()

    grams = log_foods(client, "2026-09-30", "17:50", [FoodRequest("Porotos Negros", 0.1, "kg")])
    servings = log_foods(client, "2026-09-30", "17:50", [FoodRequest("Huevo Duro", 2)])

    assert grams.entries[0]["serving_qty"] == 1
    assert servings.entries[0]["serving_qty"] == 2


def test_log_foods_uses_catalog_locale_meal_and_verified_batch_payload():
    client = _client()

    result = log_foods(
        client, "2026-09-30", "17:50", [
            FoodRequest("Porotos Negros", 100, "g"),
            FoodRequest("Huevo Duro", 2, "grande"),
        ], apply=True,
    )

    assert result.state == "verified"
    assert [(entry["quantity"], entry["unit"], entry["serving_qty"])
            for entry in result.entries] == [(100, "g", 1), (2, "grande", 2)]
    assert len(client.put_calls) == 1
    domain, path, kwargs = client.put_calls[0]
    assert (domain, path) == ("connectapi", "/nutrition-service/food/logs")
    items = kwargs["json"]["foodLogItems"]
    assert kwargs["json"]["mealDate"] == "2026-09-30"
    assert [(i["foodId"], i["servingId"], i["servingQty"], i["mealId"], i["mealTime"])
            for i in items] == [("beans", "b100", 1, 11, "17:50:00"),
                                ("egg", "e1", 2, 11, "17:50:00")]
    assert all(i["source"] == "FATSECRET" and i["regionCode"] == "CL"
               and i["languageCode"] == "es" for i in items)


def test_log_foods_preview_does_not_write():
    client = _client()

    result = log_foods(client, "2026-09-30", "17:50", [FoodRequest("Huevo Duro", 2, "grande")])

    assert result.state == "preview"
    assert "food_id" not in result.entries[0]
    assert client.put_calls == []


def test_log_foods_fails_closed_on_incomplete_initial_log_response():
    client = _client()
    client.log = {"mealDetails": []}  # missing saved-serving list: duplicate check isn't trustworthy

    result = log_foods(client, "2026-09-30", "17:50", [FoodRequest("Huevo Duro", 2)], apply=True)

    assert result.state == "failed"
    assert "incomplete" in result.message.casefold()
    assert client.put_calls == []


def test_log_foods_preview_reports_resolved_mass_not_one_gram():
    client = _client()

    result = log_foods(client, "2026-09-30", "17:50", [FoodRequest("Porotos Negros", 1)])

    assert result.state == "preview"
    assert result.entries[0]["quantity"] == 100
    assert result.entries[0]["unit"] == "g"


def test_log_foods_detects_prior_entry_mutation_even_when_log_id_remains():
    prior = {
        "logId": "old", "mealId": 11, "mealTime": "16:10:00", "servingQty": 1,
        "foodMetaData": {"foodId": "beans", "source": "FATSECRET"},
        "nutritionContent": {"servingId": "b100", "servingUnit": "g", "numberOfUnits": 100},
    }
    client = _client(existing=[prior])

    def mutate_during_put(*args, **kwargs):
        # The same log id appears in the readback, but its recorded amount changed.
        prior["servingQty"] = 2

    client.put = mutate_during_put
    result = log_foods(client, "2026-09-30", "17:50", [FoodRequest("Huevo Duro", 2, "grande")], apply=True)

    assert result.state == "verification_failed"


def test_log_foods_rejects_ambiguous_match_before_write():
    client = _client()
    client.search["results"].append(_food("Porotos Negros", "beans2", "b2", "g", 100))

    result = log_foods(client, "2026-09-30", "17:50", [FoodRequest("Porotos Negros", 100, "g")], apply=True)

    assert result.state == "conflict"
    assert "@FOOD_ID" in result.message
    assert "beans" in result.message
    assert "beans2" in result.message
    assert client.put_calls == []


def test_log_foods_prefers_existing_account_food_and_serving():
    client = _client()
    preferred = _food("Porotos Negros", "account-choice", "saved-100g", "g", 100)
    client.log["loggedFoodsWithServingSizes"] = [preferred]
    client.search["results"].append(_food("Porotos Negros", "other-choice", "other-100g", "g", 100))

    result = log_foods(client, "2026-09-30", "17:50", [FoodRequest("Porotos Negros", 100, "g")])

    assert result.state == "preview"
    assert not any(path == "/nutrition-service/food/search" for path, _ in client.calls)


def test_log_foods_rejects_duplicate_before_write():
    client = _client(existing=[{
        "logId": "old", "mealId": 11, "mealTime": "17:50:00", "servingQty": 1,
        "foodMetaData": {"foodId": "beans", "source": "FATSECRET"},
        "nutritionContent": {"servingId": "b100", "servingUnit": "g", "numberOfUnits": 100},
    }])

    result = log_foods(client, "2026-09-30", "17:50", [FoodRequest("Porotos Negros", 100, "g")], apply=True)

    assert result.state == "conflict"
    assert client.put_calls == []


def test_log_foods_rejects_duplicate_items_in_one_request():
    client = _client()
    request = FoodRequest("Huevo Duro", 2, "grande")

    result = log_foods(client, "2026-09-30", "17:50", [request, request], apply=True)

    assert result.state == "conflict"
    assert "combine" in result.message
    assert client.put_calls == []


def test_log_foods_reconciles_lost_put_without_retry():
    client = _client()
    attempts = []
    client.put = lambda *a, **k: (attempts.append(1), (_ for _ in ()).throw(TimeoutError("lost response")))[1]

    result = log_foods(client, "2026-09-30", "17:50", [FoodRequest("Huevo Duro", 2, "grande")], apply=True)

    assert result.state == "uncertain"
    assert len(client.calls) >= 3
    assert attempts == [1]


def test_log_foods_reports_partial_readback_without_retry():
    client = _client()
    client.put = lambda *a, **k: {"accepted": True}

    result = log_foods(client, "2026-09-30", "17:50", [FoodRequest("Huevo Duro", 2, "grande")], apply=True)

    assert result.state == "uncertain"
    assert "no retry" in result.message.casefold()


def test_log_foods_supports_overnight_windows():
    client = _client(time_range=("22:00:00", "02:00:00"))

    result = log_foods(client, "2026-09-30", "23:30", [FoodRequest("Huevo Duro", 1, "grande")])

    assert result.state == "preview"
    assert result.meal_name == "SNACKS"


def test_meal_end_time_is_included_in_payload_and_verified():
    client = _client()
    client.meals = {"meals": [
        {"mealId": 12, "mealName": "DINNER", "enabled": True,
         "startTime": "20:30:00", "endTime": "23:00:00"},
        {"mealId": 11, "mealName": "SNACKS", "enabled": True},
    ]}

    result = log_foods(client, "2026-09-30", "23:00", [FoodRequest("Huevo Duro", 2, "grande")], apply=True)

    assert result.state == "verified"
    assert result.meal_name == "DINNER"
    item = client.put_calls[0][2]["json"]["foodLogItems"][0]
    assert (item["mealId"], item["mealTime"]) == (12, "23:00:00")

    duplicate = log_foods(client, "2026-09-30", "23:00", [FoodRequest("Huevo Duro", 2, "grande")], apply=True)
    assert duplicate.state == "conflict"
    assert len(client.put_calls) == 1


def test_immediately_after_meal_end_uses_untimed_snacks():
    client = _client()
    client.meals = {"meals": [
        {"mealId": 12, "mealName": "DINNER", "enabled": True,
         "startTime": "20:30:00", "endTime": "23:00:00"},
        {"mealId": 11, "mealName": "SNACKS", "enabled": True},
    ]}

    result = log_foods(client, "2026-09-30", "23:00:01", [FoodRequest("Huevo Duro", 1, "grande")])

    assert result.state == "preview"
    assert result.meal_name == "SNACKS"


def test_end_of_overnight_meal_is_included():
    client = _client(time_range=("22:00:00", "02:00:00"))

    result = log_foods(client, "2026-09-30", "02:00", [FoodRequest("Huevo Duro", 1, "grande")])

    assert result.state == "preview"
    assert result.meal_name == "SNACKS"


def test_shared_meal_boundary_is_rejected_as_ambiguous():
    client = _client()
    client.meals = {"meals": [
        {"mealId": 12, "mealName": "LUNCH", "enabled": True,
         "startTime": "12:00:00", "endTime": "14:00:00"},
        {"mealId": 13, "mealName": "DINNER", "enabled": True,
         "startTime": "14:00:00", "endTime": "18:00:00"},
    ]}

    result = log_foods(client, "2026-09-30", "14:00", [FoodRequest("Huevo Duro", 1, "grande")], apply=True)

    assert result.state == "conflict"
    assert client.put_calls == []


def test_food_log_prefers_recent_personal_foods_and_reads_each_day_once():
    client = _client()
    coffee = _food("Vending blend - powder", "personal-coffee", "g100", "G", 100)
    coffee["foodMetaData"]["source"] = "GARMIN"
    beans = _food("Porotos Negros", "my-beans", "b200", "g", 200)
    client.history = {"2026-09-29": [beans, coffee], "2026-09-26": [coffee]}

    result = log_foods(client, "2026-09-30", "17:50", [
        FoodRequest("Vending blend - powder", 30, "g"),
        FoodRequest("Porotos Negros", 100, "g"),
    ])

    assert result.state == "preview"
    assert [(e["food_id"], e["serving_qty"]) for e in result.entries] == [
        ("personal-coffee", 0.3), ("my-beans", 0.5),
    ]
    assert result.entries[0]["protein"] == 1.8
    assert result.entries[0]["carbs"] == 4.98
    paths = [path for path, _ in client.calls if "/food/logs/" in path]
    assert len(paths) == len(set(paths)) == 15
    assert not any(path.endswith("/search") for path, _ in client.calls)
    assert client.put_calls == []


def test_recent_ambiguity_stops_write_and_can_be_resolved_with_explicit_id():
    client = _client()
    a = _food("Porotos Negros", "old-beans", "g100", "g", 100)
    b = _food("Porotos Negros", "new-beans", "g200", "g", 200)
    client.history = {"2026-09-29": [a], "2026-09-23": [b]}

    conflict = log_foods(client, "2026-09-30", "17:50", [
        FoodRequest("Porotos Negros", 100, "g"),
    ], apply=True)
    selected = log_foods(client, "2026-09-30", "17:50", [
        FoodRequest("Porotos Negros", 100, "g", "new-beans"),
    ])

    assert conflict.state == "conflict"
    assert "old-beans" in conflict.message and "new-beans" in conflict.message
    assert client.put_calls == []
    assert selected.state == "preview"
    assert selected.entries[0]["serving_qty"] == 0.5


def test_target_day_volume_keeps_food_id_and_verifies_history_only_grams():
    client = _client()
    client.log["loggedFoodsWithServingSizes"] = [_food("Porotos Negros", "personal", "cup", "cup", 1)]
    client.history = {
        "2026-09-29": [_food("Porotos Negros", "other", "other-g", "g", 100)],
        "2026-09-16": [_food("Porotos Negros", "personal", "personal-g", "g", 200)],
    }
    request = FoodRequest("Porotos Negros", 100, "g")

    preview = log_foods(client, "2026-09-30", "17:50", [request])
    assert preview.state == "preview"
    assert preview.entries[0]["food_id"] == "personal"
    assert preview.entries[0]["serving_qty"] == 0.5
    assert client.put_calls == []

    result = log_foods(client, "2026-09-30", "17:50", [request], apply=True)
    assert result.state == "verified"
    assert result.message == "Verified by Garmin read-back"
    assert [(entry["quantity"], entry["unit"], entry["serving_qty"]) for entry in result.entries] == [(100, "g", 0.5)]
    assert len(client.put_calls) == 1
    item, = client.put_calls[0][2]["json"]["foodLogItems"]
    assert (item["foodId"], item["servingId"], item["servingQty"]) == ("personal", "personal-g", 0.5)
    assert client.calls[-1][0].endswith("/food/logs/2026-09-30")
    assert not any(path.endswith("/search") for path, _ in client.calls)


def test_recent_volume_finds_catalog_grams_for_the_same_food_only():
    client = _client()
    client.history = {"2026-09-29": [_food("Porotos Negros", "personal", "cup", "cup", 1)]}
    client.search["results"].append(_food("Porotos Negros", "personal", "personal-g", "g", 200))

    result = log_foods(client, "2026-09-30", "17:50", [FoodRequest("Porotos Negros", 100, "g")])

    assert result.state == "preview"
    assert result.entries[0]["food_id"] == "personal"
    assert result.entries[0]["serving_qty"] == 0.5
    assert any(path.endswith("/search") for path, _ in client.calls)
    assert client.put_calls == []


def test_missing_compatible_serving_does_not_replace_personal_food():
    client = _client()
    client.history = {
        "2026-09-29": [_food("Porotos Negros", "personal", "cup", "cup", 1)],
        "2026-09-15": [_food("Porotos Negros", "personal", "old-g", "g", 200)],
    }
    before = repr(client.log)

    result = log_foods(client, "2026-09-30", "17:50", [FoodRequest("Porotos Negros", 100, "g")], apply=True)

    assert result.state == "conflict"
    assert result.entries == ()
    assert result.message == ("Garmin food 'Porotos Negros' (ID 'personal') has no compatible serving. "
                              "Available units for that food: cup. No other food was selected.")
    assert client.put_calls == []
    assert repr(client.log) == before
    assert not any(path.endswith("/2026-09-15") for path, _ in client.calls)

    alternate = log_foods(client, "2026-09-30", "17:50", [parse_food_item("Porotos Negros@personal=0.6 cup")])
    assert alternate.state == "preview"
    assert (alternate.entries[0]["food_id"], alternate.entries[0]["quantity"], alternate.entries[0]["unit"]) == (
        "personal", 0.6, "cup",
    )
    assert client.put_calls == []


def test_same_food_id_conflict_does_not_claim_id_selects_a_serving():
    client = _client()
    client.history = {
        "2026-09-29": [_food("Porotos Negros", "personal", "g100", "g", 100)],
        "2026-09-28": [_food("Porotos Negros", "personal", "g200", "g", 200)],
    }
    before = repr(client.log)

    result = log_foods(client, "2026-09-30", "17:50", [FoodRequest("Porotos Negros", 100, "g", "personal")], apply=True)

    assert result.state == "conflict"
    assert result.entries == ()
    assert result.message == ("Expected one exact food and compatible serving for 'Porotos Negros'; "
                              "found 2. A food ID does not select a serving. Serving IDs: g100, g200.")
    assert client.put_calls == []
    assert repr(client.log) == before

# Logging food in Garmin Connect

Use this procedure regardless of which assistant or model drives Training Sync.

1. Identify what was consumed: name, brand or recipe when known, preparation
   (powder/dry versus prepared), amount, unit, and local meal/date. Respect
   the requested format even if the last log used a different unit.
2. Identify the food before choosing a serving. Training Sync prefers foods
   logged on the target day, then in the preceding 14 days. Once it finds one
   exact account food, it searches for a compatible serving for **that food**,
   including in the catalog. It does not look up unlogged favorites by name.
   Use `FOOD@FOOD_ID=AMOUNT UNIT` to distinguish foods, not portions of the
   same food. If the requested unit is unavailable, the CLI reports available
   units without switching foods. A past entry does not verify its nutrition.
3. If the identity or nutrition is uncertain, compare **protein and
   carbohydrates** first, per 100 g or 100 ml on the same basis, then for the
   requested portion. For a packaged product, prefer its photo/label or the
   manufacturer's data for the same product and market. For an unbranded
   food, use comparable [USDA FoodData Central](https://fdc.nal.usda.gov/) data
   and match the preparation (e.g., raw vs cooked). An estimate for homemade
   food is not a measurement; disclose when using an approximate substitute.
   Never compare dry with prepared or total with net carbs as if equivalent.
4. If only the portion is uncertain, estimate it without changing foods.
   Use a conversion from the product label or a comparable USDA serving
   weight for the same food and preparation, not a generic cups-to-grams
   conversion. Show the estimate and its source before saving, for example:
   “100 g requested → about X cups in Garmin (USDA serving weight).” Preview
   the equivalent amount in an available unit with the same `@FOOD_ID`. The
   CLI does not consult USDA or convert volume to mass itself. Ask before
   logging if there's no reasonable estimate or the food identity would
   materially change the entry. Don't silently create a custom food, convert
   concentrations, or choose an unrelated substitute: a **vending drink in
   powder form** isn't brewed Americano.
5. Run `training-sync garmin food-log YYYY-MM-DD HH:MM --item "NAME=AMOUNT UNIT"`
   as a preview first. Check the food, portion, meal and, when supplied by
   Garmin, the preview's `protein` and `carbs` (grams for the requested
   amount). These values are from Garmin, not automatically USDA-verified.
   Only write with authorization and `--yes`. Report success only after
   read-back, and don't blindly repeat an uncertain write.

External sources are for verification, not for posting or transmitting
the user's food history. Keep any account details and personal exports out of Git.

# Campus Resource Management System: Design Explanation

## How to run
- Menu: `python campus_resource_management.py` (saves to `campus_resource_data.json`)
- Required demo: `python campus_resource_management.py --demo` (does not save anything)
- Tests: `python -m unittest -v`
- Standard library only.

## Data
- `resources`: list of dicts `{id, name, category, total, available}`.
- `fellows`: dict `{fellow_id: name}`.
- `borrow_records`: a log with one dict per successful borrow (`qty` positive) or return
  (`qty` negative): `{fellow, resource, qty, time}`. Adding up the `qty` values for a fellow and
  resource always gives what that fellow still has on loan.

## Main decisions
1. **Check everything, then change anything.** `request` runs all checks (fellow, resource,
   quantity, stock or loan limit) and only then updates the data, so a rejected request
   cannot leave partial changes.
2. **One shared function.** `borrow` and `return_item` both call `request`, so the checks and
   error messages are written once.
3. **Strict quantity.** `parse_quantity` accepts only whole numbers above zero
   (rejects 0, negatives, decimals, blanks and text).
4. **Returns are per fellow.** You can only return what *you* currently hold.
5. **Report from the loan log.** "Borrowed units" are added up from `borrow_records`;
   the most-borrowed line lists every resource tied for first place.
6. **Low stock** means strictly fewer than 3 available (Headset with 3 is not low).
7. **Actions return `(success, message)`**, so the menu only prints and the tests can
   check results without typing input.
8. **IDs ignore case and extra spaces** (`" r001 "` works). Name search ignores case and
   matches part of a name; category filter ignores case.

## Bonus: JSON saving
The data file sits next to the program file, so it is found no matter which folder you run
from. Menu option 8 shows the full transaction history and who currently holds what.
Data is saved after every successful change and loaded at start-up (starting data if no
usable file exists). Rejected requests never save. The demo turns saving off.

## Limits
Fellows are fixed at the three starting ones. There are no due dates.

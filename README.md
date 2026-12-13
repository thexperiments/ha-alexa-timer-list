# Alexa Timer List

Show all timers from [Alexa Media Player](https://github.com/alandtse/alexa_media_player) in Home Assistant's built-in [Timer list card](https://www.home-assistant.io/dashboards/timer-list/). A single `timer_list.alexa_timer` entity contains separate timer items with their own live countdowns and names, including simultaneous timers on the same Echo.

## Requirements

- Home Assistant 2026.12 or later.
- Alexa Media Player with its **Next Timer** sensors enabled. The integration uses each sensor's `sorted_all` and `process_timestamp` attributes, verified with Alexa Media Player 5.24.1. It doesn't connect to Amazon or require additional credentials.

## Install

1. In Home Assistant, open **Settings → Marketplace → Add from link**. Connect GitHub and review the Marketplace notice if prompted.
2. Add `https://github.com/thexperiments/ha-alexa-timer-list` as an **Integration**, then open its Marketplace entry and select **Install**.
3. If prompted, set up **Alexa Timer List**. Otherwise, add it under **Settings → Devices & services → Add integration**.
4. Add a **Timer list** card to your dashboard and select **Alexa Timer**. You can also use this YAML:

   ```yaml
   type: timer-list
   entity: timer_list.alexa_timer
   ```

   Check the entity ID in Home Assistant if you have renamed it or the default ID was already taken.

## How it works

The integration automatically discovers enabled Alexa Media Player timer sensors and combines their snapshots into one list. Timer identity uses the sensor's registry ID and Alexa's timer ID, so timers with the same name stay independent. A fresh empty snapshot clears an Echo's running items; an unavailable sensor does not cancel them. Active countdowns already received can finish locally while the Echo is offline, based on their last reported deadline.

The list is **read-only**. Continue starting, changing and cancelling timers on Alexa. Home Assistant can read the items with `timer_list.get_timers` and react to their lifecycle using [Timer list triggers](https://www.home-assistant.io/integrations/timer_list/#list-of-triggers). Updates from Alexa depend on when Alexa Media Player receives them, so an Alexa-side change close to the deadline may reach Home Assistant after its local finish trigger. After a Home Assistant restart, currently running or paused timers are rebuilt from Alexa's next snapshot; the short history of completed timers is not retained.

## Development

Run the tests against Home Assistant Core with Python 3.14 and [uv](https://docs.astral.sh/uv/):

```shell
uv run --no-project --python 3.14 --with 'homeassistant==2026.12.2' python -m unittest discover -s tests
```

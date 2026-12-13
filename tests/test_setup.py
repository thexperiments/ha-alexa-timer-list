"""Exercise setup and timer discovery through a local Home Assistant instance."""

from asyncio import wait_for
from datetime import timedelta
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase

from homeassistant import bootstrap, loader
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util.dt import utcnow


class TestSetup(IsolatedAsyncioTestCase):
    async def test_config_flow_discovers_multiple_timers(self):
        config_dir = self.enterContext(TemporaryDirectory())
        repository = Path(__file__).resolve().parents[1]
        copytree(
            repository / "custom_components", Path(config_dir) / "custom_components"
        )
        hass = HomeAssistant(config_dir)
        loader.async_setup(hass)
        self.addAsyncCleanup(hass.async_stop, force=True)
        await wait_for(
            bootstrap.async_from_config_dict(
                {"homeassistant": {"latitude": 0, "longitude": 0, "elevation": 0}}, hass
            ),
            timeout=15,
        )
        await hass.async_start()

        flow = await wait_for(
            hass.config_entries.flow.async_init(
                "alexa_timer_list", context={"source": "user"}
            ),
            timeout=10,
        )
        self.assertEqual(flow["type"], "create_entry", flow)
        await hass.async_block_till_done()
        entity_id = "timer_list.alexa_timer"
        self.assertEqual(hass.states.get(entity_id).state, "0")

        source = er.async_get(hass).async_get_or_create(
            "sensor",
            "alexa_media",
            "test-echo",
            suggested_object_id="echo_test_next_timer",
            translation_key="next_timer",
        )
        await hass.async_block_till_done()
        now = utcnow()
        hass.states.async_set(
            source.entity_id,
            (now + timedelta(seconds=90)).isoformat(),
            {
                "process_timestamp": now.isoformat(),
                "total_all": 2,
                "sorted_all": [
                    {
                        "id": "1",
                        "status": "ON",
                        "remainingTime": 90000,
                        "timerLabel": "Pasta",
                    },
                    {
                        "id": "2",
                        "status": "ON",
                        "remainingTime": 180000,
                        "timerLabel": "Tea",
                    },
                ],
            },
        )
        await hass.async_block_till_done()
        self.assertEqual(hass.states.get(entity_id).state, "2")
        response = await hass.services.async_call(
            "timer_list",
            "get_timers",
            {"entity_id": entity_id},
            blocking=True,
            return_response=True,
        )
        self.assertEqual(
            {item["name"] for item in response[entity_id]["timers"]}, {"Pasta", "Tea"}
        )
        self.assertTrue(await hass.config_entries.async_unload(flow["result"].entry_id))
        self.assertEqual(hass.states.get(entity_id).state, "unavailable")

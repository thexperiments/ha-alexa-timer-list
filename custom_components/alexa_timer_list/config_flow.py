"""Set up a single list for Alexa Media Player timers."""

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import DOMAIN


class AlexaTimerListConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up the integration without credentials or per-device configuration."""

    VERSION = 1

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        """Create the household's single Alexa timer list."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="Alexa Timer List", data={})

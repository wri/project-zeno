from src.api.repositories import dashboard_writer
from src.api.repositories.postgres_monitored_dashboards import (
    PostgresMonitoredDashboards,
)
from src.api.repositories.subscription_repository import (
    PostgresSubscriptionRepository,
)
from src.api.services.subscription import (
    Dataset,
    SubscriptionChannel,
    SubscriptionTarget,
)
from tests.api.test_dashboards import PARANA, _create_user


async def _dashboard(user_id, name, channels):
    dashboard_id = await dashboard_writer.create_dashboard(
        user_id=user_id, name=name, aois=[PARANA]
    )
    dashboard = await dashboard_writer.get_dashboard(dashboard_id)
    target = SubscriptionTarget(
        dashboard_id=dashboard.id,
        aoi_id=dashboard.aois[0].id,
        user_id=user_id,
        eligible_datasets=frozenset(Dataset),
    )
    await PostgresSubscriptionRepository().set_channels(
        target, Dataset.INTEGRATED_ALERTS, channels
    )
    return dashboard_id


async def test_lists_only_the_users_dashboards_with_their_monitored_datasets():
    await _create_user("monitored-owner")
    await _create_user("monitored-other")
    emailed = await _dashboard(
        "monitored-owner", "Emailed", {SubscriptionChannel.EMAIL}
    )
    quiet = await _dashboard("monitored-owner", "Quiet", set())
    await _dashboard(
        "monitored-other", "Not mine", {SubscriptionChannel.EMAIL}
    )

    dashboards = await PostgresMonitoredDashboards().list_for_user(
        "monitored-owner"
    )

    by_id = {str(dashboard.id): dashboard for dashboard in dashboards}
    assert set(by_id) == {emailed, quiet}
    assert by_id[emailed].monitored_datasets == ("integrated_alerts",)
    assert by_id[quiet].monitored_datasets == ()
    assert by_id[emailed].aoi["src_id"] == PARANA["src_id"]


async def test_gets_one_of_the_users_dashboards_only():
    await _create_user("single-owner")
    await _create_user("single-other")
    mine = await _dashboard(
        "single-owner", "Mine", {SubscriptionChannel.EMAIL}
    )
    theirs = await _dashboard("single-other", "Theirs", set())
    repository = PostgresMonitoredDashboards()

    dashboard = await repository.get_for_user("single-owner", mine)

    assert dashboard.name == "Mine"
    assert dashboard.monitored_datasets == ("integrated_alerts",)
    assert await repository.get_for_user("single-owner", theirs) is None

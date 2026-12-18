from uuid import uuid4

import pytest

from src.api.services.subscription import (
    Dataset,
    NotEligibleForSubscriptionError,
    SubscriptionChannel,
    SubscriptionChannelRepository,
    SubscriptionService,
    SubscriptionTarget,
)

EMAIL = SubscriptionChannel.EMAIL
ALERTS = Dataset.INTEGRATED_ALERTS
FIRES = Dataset.VIIRS


class FakeRepository(SubscriptionChannelRepository):
    def __init__(self, owned=(), removed=None):
        self.saved = {}
        self.owned = list(owned)
        self.removed = removed or {}
        self.added = []

    async def set_channels(self, target, dataset, channels):
        self.saved[dataset] = channels

    async def remove_channel_for_user(self, user_id, channel):
        return self.removed

    async def find_owned_targets(self, user_id, dashboard_ids):
        return [t for t in self.owned if t.dashboard_id in dashboard_ids]

    async def add_channel(self, targets, dataset, channel):
        self.added.append((targets, dataset, channel))


def target(*eligible):
    return SubscriptionTarget(
        dashboard_id=uuid4(),
        aoi_id=uuid4(),
        user_id="u1",
        eligible_datasets=frozenset(eligible),
    )


async def test_email_on_for_an_eligible_dashboard_is_saved():
    repository = FakeRepository()

    await SubscriptionService(repository).update(
        target(ALERTS), {ALERTS}, {EMAIL}
    )

    assert repository.saved == {ALERTS: {EMAIL}}


async def test_email_on_for_an_ineligible_dashboard_writes_nothing():
    repository = FakeRepository()

    with pytest.raises(NotEligibleForSubscriptionError):
        await SubscriptionService(repository).update(
            target(), {ALERTS}, {EMAIL}
        )

    assert repository.saved == {}


async def test_email_off_needs_no_eligibility():
    repository = FakeRepository()

    await SubscriptionService(repository).update(target(), {ALERTS}, set())

    assert repository.saved == {ALERTS: set()}


async def test_fires_email_is_checked_against_fires_eligibility_only():
    repository = FakeRepository()

    with pytest.raises(NotEligibleForSubscriptionError) as error:
        await SubscriptionService(repository).update(
            target(ALERTS), {FIRES}, {EMAIL}
        )

    assert "fire" in str(error.value).lower()
    assert repository.saved == {}


async def test_fires_email_saves_fires_and_leaves_integrated_alerts_alone():
    repository = FakeRepository()

    await SubscriptionService(repository).update(
        target(ALERTS, FIRES), {FIRES}, {EMAIL}
    )

    assert repository.saved == {FIRES: {EMAIL}}


async def test_one_ineligible_dataset_stops_the_whole_write():
    repository = FakeRepository()

    with pytest.raises(NotEligibleForSubscriptionError):
        await SubscriptionService(repository).update(
            target(ALERTS), {ALERTS, FIRES}, {EMAIL}
        )

    assert repository.saved == {}


async def test_turning_email_off_for_a_user_returns_dashboards_per_dataset():
    changed = {ALERTS: [uuid4(), uuid4()], FIRES: [uuid4()]}
    repository = FakeRepository(removed=changed)

    result = await SubscriptionService(repository).remove_for_user("u1", EMAIL)

    assert result == changed


async def test_turning_email_on_for_many_skips_ineligible_and_unowned():
    eligible, ineligible, unowned = target(ALERTS), target(), uuid4()
    repository = FakeRepository(owned=[eligible, ineligible])

    result = await SubscriptionService(repository).add_for_user(
        "u1",
        EMAIL,
        {
            ALERTS: [
                eligible.dashboard_id,
                ineligible.dashboard_id,
                unowned,
            ]
        },
    )

    assert result.subscribed == {ALERTS: [eligible.dashboard_id]}
    assert set(result.skipped) == {ineligible.dashboard_id, unowned}
    assert repository.added == [([eligible], ALERTS, EMAIL)]


async def test_undo_restores_each_dataset_for_exactly_its_own_dashboards():
    both, alerts_only = target(ALERTS, FIRES), target(ALERTS, FIRES)
    repository = FakeRepository(owned=[both, alerts_only])

    result = await SubscriptionService(repository).add_for_user(
        "u1",
        EMAIL,
        {
            ALERTS: [both.dashboard_id, alerts_only.dashboard_id],
            FIRES: [both.dashboard_id],
        },
    )

    assert result.subscribed == {
        ALERTS: [both.dashboard_id, alerts_only.dashboard_id],
        FIRES: [both.dashboard_id],
    }
    assert result.skipped == []
    assert repository.added == [
        ([both, alerts_only], ALERTS, EMAIL),
        ([both], FIRES, EMAIL),
    ]


async def test_undo_skips_a_dataset_the_dashboard_lost_eligibility_for():
    lost_fires = target(ALERTS)
    repository = FakeRepository(owned=[lost_fires])

    result = await SubscriptionService(repository).add_for_user(
        "u1",
        EMAIL,
        {
            ALERTS: [lost_fires.dashboard_id],
            FIRES: [lost_fires.dashboard_id],
        },
    )

    assert result.subscribed == {ALERTS: [lost_fires.dashboard_id]}
    assert result.skipped == [lost_fires.dashboard_id]
    assert repository.added == [([lost_fires], ALERTS, EMAIL)]

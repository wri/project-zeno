from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from uuid import UUID


class AoiType(str, Enum):
    ADMIN = "admin"
    PROTECTED_AREA = "protected_area"
    KEY_BIODIVERSITY_AREA = "key_biodiversity_area"
    INDIGENOUS_LAND = "indigenous_land"
    CUSTOM = "custom"
    CONCESSION = "concession"


class Dataset(str, Enum):
    INTEGRATED_ALERTS = "integrated_alerts"
    VIIRS = "viirs"


class SubscriptionChannel(str, Enum):
    EMAIL = "email"


@dataclass
class Subscription:
    subscription_id: UUID
    dashboard_id: UUID
    user_id: str
    user_email: str
    aoi_type: AoiType
    aoi_id: str
    dataset: Dataset
    created_at: datetime


@dataclass
class SubscriptionTarget:
    """The dashboard, its area and its owner that a subscription belongs to."""

    dashboard_id: UUID
    aoi_id: UUID
    user_id: str
    # The datasets the dashboard has a widget for, so email can be on.
    eligible_datasets: frozenset[Dataset]


def eligible_datasets(dashboard) -> frozenset[Dataset]:
    """The datasets a dashboard row has a widget for. The one place that
    pairs each dataset with its eligibility column."""
    return frozenset(
        dataset
        for dataset, eligible in (
            (Dataset.INTEGRATED_ALERTS, dashboard.eligible_for_subscription),
            (Dataset.VIIRS, dashboard.eligible_for_viirs_subscription),
        )
        if eligible
    )


_NEEDS = {
    Dataset.INTEGRATED_ALERTS: "an integrated alerts chart or map",
    Dataset.VIIRS: "a fires (VIIRS) chart or map",
}


class NotEligibleForSubscriptionError(Exception):
    def __init__(self, dataset: Dataset):
        super().__init__(
            f"Notification emails need {_NEEDS[dataset]} on the dashboard"
        )


class SubscriptionRepository(ABC):
    @abstractmethod
    async def list_active(self) -> list[Subscription]: ...


@dataclass
class BulkSubscribeResult:
    subscribed: dict[Dataset, list[UUID]]
    # Dashboards with at least one requested dataset left unsubscribed.
    skipped: list[UUID]


class SubscriptionChannelRepository(ABC):
    @abstractmethod
    async def set_channels(
        self,
        target: SubscriptionTarget,
        dataset: Dataset,
        channels: set[SubscriptionChannel],
    ) -> None: ...

    @abstractmethod
    async def remove_channel_for_user(
        self, user_id: str, channel: SubscriptionChannel
    ) -> dict[Dataset, list[UUID]]:
        """Removes the channel from all of the user's dashboards and returns
        the dashboards that had it, per dataset."""

    @abstractmethod
    async def find_owned_targets(
        self, user_id: str, dashboard_ids: list[UUID]
    ) -> list[SubscriptionTarget]:
        """The listed dashboards that the user owns and that have an area."""

    @abstractmethod
    async def add_channel(
        self,
        targets: list[SubscriptionTarget],
        dataset: Dataset,
        channel: SubscriptionChannel,
    ) -> None: ...


class SubscriptionService:
    """Subscribes a dashboard to channels or unsubscribes it."""

    def __init__(self, repository: SubscriptionChannelRepository):
        self.repository = repository

    async def update(
        self,
        target: SubscriptionTarget,
        datasets: set[Dataset],
        requested: set[SubscriptionChannel],
    ) -> None:
        """Saves the requested channels for each dataset. Nothing is saved
        if email is asked for on a dashboard not eligible for subscription."""
        # Eligibility is read before the write without a lock, so a widget
        # removed in between can leave email on. Lock the dashboard row if
        # that matters.
        if SubscriptionChannel.EMAIL in requested:
            for dataset in datasets:
                if dataset not in target.eligible_datasets:
                    raise NotEligibleForSubscriptionError(dataset)
        for dataset in datasets:
            await self.repository.set_channels(target, dataset, requested)

    async def remove_for_user(
        self, user_id: str, channel: SubscriptionChannel
    ) -> dict[Dataset, list[UUID]]:
        """Turns the channel off for every dashboard the user subscribed."""
        return await self.repository.remove_channel_for_user(user_id, channel)

    async def add_for_user(
        self,
        user_id: str,
        channel: SubscriptionChannel,
        dashboards: dict[Dataset, list[UUID]],
    ) -> BulkSubscribeResult:
        """Turns the channel on, per dataset, for the user's own dashboards
        listed under it. A dashboard that is not eligible for a dataset, or
        not the user's, is skipped for that dataset."""
        requested = list(
            dict.fromkeys(i for ids in dashboards.values() for i in ids)
        )
        targets = await self.repository.find_owned_targets(user_id, requested)
        subscribed: dict[Dataset, list[UUID]] = {}
        skipped: dict[UUID, None] = {}
        for dataset, ids in dashboards.items():
            eligible = [
                t
                for t in targets
                if t.dashboard_id in ids and dataset in t.eligible_datasets
            ]
            done = {t.dashboard_id for t in eligible}
            if eligible:
                await self.repository.add_channel(eligible, dataset, channel)
                subscribed[dataset] = [t.dashboard_id for t in eligible]
            skipped.update((i, None) for i in ids if i not in done)
        return BulkSubscribeResult(
            subscribed=subscribed, skipped=list(skipped)
        )

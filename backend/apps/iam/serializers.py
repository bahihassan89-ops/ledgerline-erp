from django.contrib.auth import password_validation
from django.utils import timezone
from rest_framework import serializers

from apps.core.serializers_base import CompanyScopedSerializer

from .models import DailyActivitySummary, GlobalRole, Membership, PresenceEvent, Role, Team, User, UserPresence
from .permissions_catalog import CATALOG, GLOBAL_CATALOG
from .presence import today_minutes


class RoleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Role
        fields = ["id", "name", "description", "level", "permissions", "approval_limit", "active",
                  "is_business_approver"]

    def validate_permissions(self, value):
        unknown = set(value) - set(CATALOG)
        if unknown:
            raise serializers.ValidationError(f"Unknown permissions: {', '.join(sorted(unknown))}")
        return sorted(set(value))

    def validate(self, attrs):
        is_ba = attrs.get("is_business_approver", getattr(self.instance, "is_business_approver", False))
        level = attrs.get("level", getattr(self.instance, "level", 1))
        permissions = attrs.get("permissions", getattr(self.instance, "permissions", []))
        if is_ba:
            allowed = {"approvals.request.decide", "approvals.request.view"}
            extra = set(permissions) - allowed
            if extra:
                raise serializers.ValidationError(
                    {"permissions": f"A business-approver role is approval-only: {', '.join(sorted(extra))} "
                                     "not allowed."})
            if not (5 < level <= 10):
                raise serializers.ValidationError({"level": "A business-approver role's level must be 6-10."})
        elif level > 5:
            raise serializers.ValidationError({"level": "Level must be between 0 and 5."})
        # Anti-escalation: you cannot grant permissions you do not hold yourself.
        req = self.context["request"]
        company = self.context["company"]
        if not req.user.is_superuser:
            mine = req.user.permissions_for(company.pk)
            extra = set(permissions) - mine
            if extra:
                raise serializers.ValidationError(
                    {"permissions": f"You cannot grant permissions you don't have: {', '.join(sorted(extra))}"})
        return attrs


class GlobalRoleSerializer(serializers.ModelSerializer):
    class Meta:
        model = GlobalRole
        fields = ["id", "name", "description", "level", "permissions", "active"]

    def validate_permissions(self, value):
        unknown = set(value) - set(GLOBAL_CATALOG)
        if unknown:
            raise serializers.ValidationError(f"Unknown global permissions: {', '.join(sorted(unknown))}")
        return sorted(set(value))

    def validate_level(self, value):
        if value > 5:
            raise serializers.ValidationError("Level must be between 0 and 5.")
        return value

    def validate(self, attrs):
        req = self.context["request"]
        if not req.user.is_superuser:
            mine = req.user.global_permissions()
            extra = set(attrs.get("permissions", [])) - mine
            if extra:
                raise serializers.ValidationError(
                    {"permissions": f"You cannot grant global permissions you don't have: {', '.join(sorted(extra))}"})
        return attrs


class TeamSerializer(CompanyScopedSerializer):
    """A department grouping (Inventory Team, Procurement Team, ...). `lead`/`member_ids` are
    checked against the caller's company by CompanyScopedSerializer.validate() (every FK/M2M value
    must belong to `self.context['company']`)."""
    lead_name = serializers.SerializerMethodField()
    member_ids = serializers.PrimaryKeyRelatedField(source="members", many=True, queryset=Membership.objects.all(),
                                                     required=False)
    member_names = serializers.SerializerMethodField()

    class Meta:
        model = Team
        fields = ["id", "name", "department", "lead", "lead_name", "member_ids", "member_names", "active"]

    def get_lead_name(self, obj):
        return obj.lead.user.get_full_name() or obj.lead.user.username if obj.lead_id else ""

    def get_member_names(self, obj):
        return [m.user.get_full_name() or m.user.username for m in obj.members.all()]


class UserPresenceSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True)
    full_name = serializers.SerializerMethodField()
    company_name = serializers.CharField(source="company.name", read_only=True, default="")
    status = serializers.SerializerMethodField()
    active_today_minutes = serializers.SerializerMethodField()
    time_on_page_minutes = serializers.SerializerMethodField()

    class Meta:
        model = UserPresence
        fields = ["user", "username", "full_name", "company", "company_name", "module_code", "section",
                  "status", "last_heartbeat", "active_today_minutes", "time_on_page_minutes"]

    def get_full_name(self, obj):
        return obj.user.get_full_name() or obj.user.username

    def get_status(self, obj):
        return obj.status()

    def get_active_today_minutes(self, obj):
        return str(today_minutes(obj.user, obj.company))

    def get_time_on_page_minutes(self, obj):
        """How long they've been on their *current* module/section -- the timestamp of the most
        recent login/switch event that put them there (a bare heartbeat checkpoint doesn't move
        this, since it fires on no change; see presence.heartbeat())."""
        if obj.status() == "offline":
            return None
        started = (PresenceEvent.objects.filter(user=obj.user, event__in=["login", "switch"])
                  .order_by("-at").values_list("at", flat=True).first())
        return round((timezone.now() - started).total_seconds() / 60, 1) if started else None


class DailyActivitySummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = DailyActivitySummary
        fields = ["id", "company", "date", "active_minutes"]


class PresenceEventSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True)
    company_name = serializers.CharField(source="company.name", read_only=True, default="")

    class Meta:
        model = PresenceEvent
        fields = ["id", "at", "user", "username", "company", "company_name", "module_code", "section", "event"]


class UserSerializer(serializers.ModelSerializer):
    """Users as seen from the current company (roles are per company)."""
    roles = serializers.SerializerMethodField()
    role_ids = serializers.ListField(child=serializers.IntegerField(), write_only=True, required=False)
    global_roles = serializers.SerializerMethodField()
    global_role_ids = serializers.ListField(child=serializers.IntegerField(), write_only=True, required=False)
    password = serializers.CharField(write_only=True, required=False, trim_whitespace=False)
    locked = serializers.SerializerMethodField()
    membership_active = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "username", "email", "first_name", "last_name", "is_active", "mfa_enabled", "last_login",
                  "roles", "role_ids", "global_roles", "global_role_ids", "password", "locked",
                  "must_change_password", "membership_active"]
        # is_active is the GLOBAL account switch (used at login, apps.iam.auth_views) -- it is
        # NOT scoped to the current company, so this per-company admin screen must not let someone
        # toggle it (that would silently lock the user out of every OTHER company they also
        # belong to). "Remove from this company" is membership_active below, via the dedicated
        # deactivate/reactivate actions on UserViewSet, which only touch this company's Membership.
        read_only_fields = ["is_active", "mfa_enabled", "last_login"]

    def get_membership_active(self, obj):
        m = obj.memberships.filter(company=self.context["company"]).first()
        return m.active if m else True

    def get_global_roles(self, obj):
        return [{"id": r.pk, "name": r.name, "level": r.level} for r in obj.global_roles.filter(active=True)]

    def validate_global_role_ids(self, ids):
        if not ids:
            # An empty list is never an escalation (nothing is being granted), and the frontend
            # always includes this field -- even "[]" -- on every user create/edit, including for
            # ordinary (non-CEO) admins who can't even see the global-roles UI (Admin.tsx only
            # fetches /global-roles/ for someone who can grant them). Without this short-circuit,
            # the CEO-only check below rejected the field outright for anyone but the CEO/a
            # superuser, which blocked EVERY ordinary user create/edit company-wide -- found by
            # reproducing "New user" -> Save as the bootstrapped admin and getting "Only the CEO
            # can assign global (cross-company) roles" despite not touching any global role.
            return []
        req = self.context["request"]
        # Only the CEO (the one role bundle holding "company.activate") or a superuser may grant
        # cross-company authority -- GlobalRole assignment is strictly more sensitive than
        # assigning a per-company Role, so it does not fall under membership.grant_any_company.
        if not req.user.is_superuser and not req.user.has_global_perm("company.activate"):
            raise serializers.ValidationError("Only the CEO can assign global (cross-company) roles.")
        roles = list(GlobalRole.objects.filter(pk__in=ids))
        if len(roles) != len(set(ids)):
            raise serializers.ValidationError("Unknown global role.")
        return roles

    def _apply_global_roles(self, user, roles):
        if roles is not None:
            user.global_roles.set(roles)

    def get_roles(self, obj):
        m = obj.membership(self.context["company"].pk)
        return ([{"id": r.pk, "name": r.name, "level": r.level, "is_business_approver": r.is_business_approver}
                 for r in m.roles.all()] if m else [])

    def get_locked(self, obj):
        return obj.is_locked()

    def validate_role_ids(self, ids):
        company = self.context["company"]
        roles = list(Role.objects.filter(company=company, pk__in=ids))
        if len(roles) != len(set(ids)):
            raise serializers.ValidationError("Unknown role for this company.")
        req = self.context["request"]
        # A Central Accounting Manager (global "membership.grant_any_company") sets up roles in
        # companies they hold no personal Membership in -- same anti-escalation bypass as superuser.
        if not req.user.is_superuser and not req.user.has_global_perm("membership.grant_any_company"):
            mine = req.user.permissions_for(company.pk)
            my_level = req.user.level_for(company.pk)
            for r in roles:
                if not set(r.permissions) <= mine:
                    raise serializers.ValidationError(f"You cannot assign role '{r.name}': it grants rights you lack.")
                # Business-approver levels (6-10) sit outside the 0-5 accounting ladder "my_level"
                # measures (item #23), so they're gated by the permissions check above only.
                if not r.is_business_approver and r.level > my_level:
                    raise serializers.ValidationError(f"You cannot assign role '{r.name}': its level is above yours.")
            if self.instance and self.instance.pk == req.user.pk:
                raise serializers.ValidationError("You cannot change your own roles.")
        return roles

    def validate(self, attrs):
        pwd = attrs.get("password")
        if pwd:
            password_validation.validate_password(pwd, self.instance or User(username=attrs.get("username", ""),
                                                                              email=attrs.get("email", "")))
        elif not self.instance:
            raise serializers.ValidationError({"password": "An initial password is required."})
        return attrs

    def _apply_roles(self, user, roles):
        company = self.context["company"]
        m, _ = Membership.objects.get_or_create(user=user, company=company)
        if roles is not None:
            m.roles.set(roles)

    def create(self, validated):
        roles = validated.pop("role_ids", [])
        global_roles = validated.pop("global_role_ids", None)
        pwd = validated.pop("password")
        user = User(**validated)
        user.set_password(pwd)
        user.must_change_password = True
        user.save()
        self._apply_roles(user, roles)
        self._apply_global_roles(user, global_roles)
        return user

    def update(self, instance, validated):
        roles = validated.pop("role_ids", None)
        global_roles = validated.pop("global_role_ids", None)
        pwd = validated.pop("password", None)
        req = self.context["request"]
        if instance.is_superuser and not req.user.is_superuser:
            raise serializers.ValidationError("Only a superuser can modify a superuser.")
        for k, v in validated.items():
            setattr(instance, k, v)
        if pwd:
            instance.set_password(pwd)
            instance.must_change_password = True
        instance.save()
        self._apply_roles(instance, roles)
        self._apply_global_roles(instance, global_roles)
        return instance

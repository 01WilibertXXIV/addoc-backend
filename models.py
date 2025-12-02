from typing import Any, Optional

from sqlalchemy import Column, Enum, ForeignKey, Index, Integer, LargeBinary, REAL, Table, Text, UniqueConstraint, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.sql.sqltypes import NullType

class Base(DeclarativeBase):
    pass


class ActivityTypes(Base):
    __tablename__ = 'activity_types'
    __table_args__ = (
        Index('activity_types_name_unique', 'name', unique=True),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    color: Mapped[Optional[str]] = mapped_column(Text)
    description: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    project_activity_types: Mapped[list['ProjectActivityTypes']] = relationship('ProjectActivityTypes', back_populates='activity_type')


class Contacts(Base):
    __tablename__ = 'contacts'

    notion_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[Optional[str]] = mapped_column(Text)
    email: Mapped[Optional[str]] = mapped_column(Text)
    phone: Mapped[Optional[str]] = mapped_column(Text)
    job_title: Mapped[Optional[str]] = mapped_column(Text)
    website: Mapped[Optional[str]] = mapped_column(Text)
    country: Mapped[Optional[str]] = mapped_column(Text)
    region: Mapped[Optional[str]] = mapped_column(Text)
    type: Mapped[Optional[str]] = mapped_column(Text)
    digital_maturity: Mapped[Optional[int]] = mapped_column(Integer)
    employee_count: Mapped[Optional[int]] = mapped_column(Integer)
    industry: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[Optional[int]] = mapped_column(Integer)
    last_edited_at: Mapped[Optional[int]] = mapped_column(Integer)
    created_by: Mapped[Optional[str]] = mapped_column(Text)
    last_edited_by: Mapped[Optional[str]] = mapped_column(Text)
    archived: Mapped[Optional[int]] = mapped_column(Integer)
    in_trash: Mapped[Optional[int]] = mapped_column(Integer)
    notion_url: Mapped[Optional[str]] = mapped_column(Text)
    projects_legacy: Mapped[Optional[str]] = mapped_column(Text)
    projects: Mapped[Optional[str]] = mapped_column(Text)
    reservations: Mapped[Optional[str]] = mapped_column(Text)
    individuals: Mapped[Optional[str]] = mapped_column(Text)
    organizations: Mapped[Optional[str]] = mapped_column(Text)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    analytics_client: Mapped[Optional[str]] = mapped_column(Text)
    analytics_contacts: Mapped[Optional[str]] = mapped_column(Text)
    related_test_projects: Mapped[Optional[str]] = mapped_column(Text)
    target_departments: Mapped[Optional[str]] = mapped_column(Text)
    country_color: Mapped[Optional[str]] = mapped_column(Text)
    region_color: Mapped[Optional[str]] = mapped_column(Text)
    type_color: Mapped[Optional[str]] = mapped_column(Text)
    industry_colors: Mapped[Optional[str]] = mapped_column(Text)

    contact_lead_sources: Mapped[list['ContactLeadSources']] = relationship('ContactLeadSources', back_populates='contact')
    project_clients: Mapped[list['ProjectClients']] = relationship('ProjectClients', back_populates='contact')
    project_contacts: Mapped[list['ProjectContacts']] = relationship('ProjectContacts', back_populates='contact')
    project_leads: Mapped[list['ProjectLeads']] = relationship('ProjectLeads', back_populates='contact')
    task_contacts: Mapped[list['TaskContacts']] = relationship('TaskContacts', back_populates='contact')


# FTS5 virtual table - excluded from SQLAlchemy models (virtual tables don't need ORM mapping)
# t_contacts_fts5 = Table(
#     'contacts_fts5', Base.metadata,
#     Column('id', NullType),
#     Column('name', NullType),
#     Column('email', NullType),
#     Column('job_title', NullType)
# )


# FTS5 internal tables - excluded from SQLAlchemy models
# These are virtual table internals that don't need ORM mapping
# class ContactsFts5Config(Base):
#     __tablename__ = 'contacts_fts5_config'
#     k: Mapped[Any] = mapped_column(NullType, primary_key=True)
#     v: Mapped[Optional[Any]] = mapped_column(NullType)
# 
# class ContactsFts5Content(Base):
#     __tablename__ = 'contacts_fts5_content'
#     id: Mapped[Optional[int]] = mapped_column(Integer, primary_key=True)
#     c0: Mapped[Optional[Any]] = mapped_column(NullType)
#     c1: Mapped[Optional[Any]] = mapped_column(NullType)
#     c2: Mapped[Optional[Any]] = mapped_column(NullType)
#     c3: Mapped[Optional[Any]] = mapped_column(NullType)
# 
# class ContactsFts5Data(Base):
#     __tablename__ = 'contacts_fts5_data'
#     id: Mapped[Optional[int]] = mapped_column(Integer, primary_key=True)
#     block: Mapped[Optional[bytes]] = mapped_column(LargeBinary)
# 
# class ContactsFts5Docsize(Base):
#     __tablename__ = 'contacts_fts5_docsize'
#     id: Mapped[Optional[int]] = mapped_column(Integer, primary_key=True)
#     sz: Mapped[Optional[bytes]] = mapped_column(LargeBinary)
# 
# class ContactsFts5Idx(Base):
#     __tablename__ = 'contacts_fts5_idx'
#     segid: Mapped[Any] = mapped_column(NullType, primary_key=True)
#     term: Mapped[Any] = mapped_column(NullType, primary_key=True)
#     pgno: Mapped[Optional[Any]] = mapped_column(NullType)


class Events(Base):
    __tablename__ = 'events'
    __table_args__ = (
        Index('events_notion_id_unique', 'notion_id', unique=True),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    created_time: Mapped[int] = mapped_column(Integer, nullable=False)
    last_edited_time: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    notion_id: Mapped[Optional[str]] = mapped_column(Text)
    notion_url: Mapped[Optional[str]] = mapped_column(Text)
    date_de_diffusion: Mapped[Optional[int]] = mapped_column(Integer)
    statut: Mapped[Optional[str]] = mapped_column(Text)
    statut_color: Mapped[Optional[str]] = mapped_column(Text)
    departement: Mapped[Optional[str]] = mapped_column(Text)
    departement_color: Mapped[Optional[str]] = mapped_column(Text)
    plateforme: Mapped[Optional[str]] = mapped_column(Text)
    plateforme_colors: Mapped[Optional[str]] = mapped_column(Text)
    pour_qui: Mapped[Optional[str]] = mapped_column(Text)
    pour_qui_colors: Mapped[Optional[str]] = mapped_column(Text)
    diffusion_programmee: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('false'))
    responsable: Mapped[Optional[str]] = mapped_column(Text)

    project_events: Mapped[list['ProjectEvents']] = relationship('ProjectEvents', back_populates='event')


class Files(Base):
    __tablename__ = 'files'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[Optional[int]] = mapped_column(Integer)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('\'"2025-12-02T02:44:42.575Z"\''))


class LeadSources(Base):
    __tablename__ = 'lead_sources'

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    color: Mapped[Optional[str]] = mapped_column(Text)
    description: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    contact_lead_sources: Mapped[list['ContactLeadSources']] = relationship('ContactLeadSources', back_populates='lead_source')
    project_lead_sources: Mapped[list['ProjectLeadSources']] = relationship('ProjectLeadSources', back_populates='lead_source')


class Notes(Base):
    __tablename__ = 'notes'

    notion_id: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[Optional[str]] = mapped_column(Text)
    type: Mapped[Optional[str]] = mapped_column(Text)
    type_color: Mapped[Optional[str]] = mapped_column(Text)
    date: Mapped[Optional[int]] = mapped_column(Integer)
    project: Mapped[Optional[str]] = mapped_column(Text)
    project_1: Mapped[Optional[str]] = mapped_column(Text)
    client: Mapped[Optional[str]] = mapped_column(Text)
    contact_migration: Mapped[Optional[str]] = mapped_column(Text)
    related_test_projects: Mapped[Optional[str]] = mapped_column(Text)
    content: Mapped[Optional[str]] = mapped_column(Text)
    participants: Mapped[Optional[str]] = mapped_column(Text)
    person: Mapped[Optional[str]] = mapped_column(Text)
    author: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[Optional[int]] = mapped_column(Integer)
    last_edited_at: Mapped[Optional[int]] = mapped_column(Integer)
    created_by: Mapped[Optional[str]] = mapped_column(Text)
    last_edited_by: Mapped[Optional[str]] = mapped_column(Text)
    notion_url: Mapped[Optional[str]] = mapped_column(Text)
    archived: Mapped[Optional[int]] = mapped_column(Integer)
    in_trash: Mapped[Optional[int]] = mapped_column(Integer)

    project_notes: Mapped[list['ProjectNotes']] = relationship('ProjectNotes', back_populates='note')


# FTS5 virtual table - excluded from SQLAlchemy models
# t_notes_fts5 = Table(
#     'notes_fts5', Base.metadata,
#     Column('id', NullType),
#     Column('title', NullType),
#     Column('content', NullType)
# )

# FTS5 internal tables - excluded from SQLAlchemy models
# class NotesFts5Config(Base):
#     __tablename__ = 'notes_fts5_config'
#     k: Mapped[Any] = mapped_column(NullType, primary_key=True)
#     v: Mapped[Optional[Any]] = mapped_column(NullType)
# 
# class NotesFts5Content(Base):
#     __tablename__ = 'notes_fts5_content'
#     id: Mapped[Optional[int]] = mapped_column(Integer, primary_key=True)
#     c0: Mapped[Optional[Any]] = mapped_column(NullType)
#     c1: Mapped[Optional[Any]] = mapped_column(NullType)
#     c2: Mapped[Optional[Any]] = mapped_column(NullType)
# 
# class NotesFts5Data(Base):
#     __tablename__ = 'notes_fts5_data'
#     id: Mapped[Optional[int]] = mapped_column(Integer, primary_key=True)
#     block: Mapped[Optional[bytes]] = mapped_column(LargeBinary)
# 
# class NotesFts5Docsize(Base):
#     __tablename__ = 'notes_fts5_docsize'
#     id: Mapped[Optional[int]] = mapped_column(Integer, primary_key=True)
#     sz: Mapped[Optional[bytes]] = mapped_column(LargeBinary)
# 
# class NotesFts5Idx(Base):
#     __tablename__ = 'notes_fts5_idx'
#     segid: Mapped[Any] = mapped_column(NullType, primary_key=True)
#     term: Mapped[Any] = mapped_column(NullType, primary_key=True)
#     pgno: Mapped[Optional[Any]] = mapped_column(NullType)


class Projects(Base):
    __tablename__ = 'projects'

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    created_time: Mapped[int] = mapped_column(Integer, nullable=False)
    last_edited_time: Mapped[int] = mapped_column(Integer, nullable=False)
    nom_du_projet: Mapped[str] = mapped_column(Text, nullable=False)
    notion_url: Mapped[Optional[str]] = mapped_column(Text)
    resume_projet: Mapped[Optional[str]] = mapped_column(Text)
    comm: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('false'))
    statut: Mapped[Optional[str]] = mapped_column(Text)
    priorite_operationnelle: Mapped[Optional[str]] = mapped_column(Text)
    studio_type: Mapped[Optional[str]] = mapped_column(Text)
    studio_certitude: Mapped[Optional[str]] = mapped_column(Text)
    type_facturation: Mapped[Optional[str]] = mapped_column(Text)
    equipe: Mapped[Optional[str]] = mapped_column(Text)
    types_activites: Mapped[Optional[str]] = mapped_column(Text)
    budget_cout_total: Mapped[Optional[float]] = mapped_column(REAL)
    budget_prod: Mapped[Optional[float]] = mapped_column(REAL)
    budget_pub: Mapped[Optional[float]] = mapped_column(REAL)
    budget_cachet_transport: Mapped[Optional[float]] = mapped_column(REAL)
    nb_h_estime: Mapped[Optional[float]] = mapped_column(REAL)
    nb_h_effectue: Mapped[Optional[float]] = mapped_column(REAL)
    nb_h_restantes: Mapped[Optional[float]] = mapped_column(REAL)
    pct_h_restantes: Mapped[Optional[float]] = mapped_column(REAL)
    complexite: Mapped[Optional[float]] = mapped_column(REAL)
    portee_importance: Mapped[Optional[float]] = mapped_column(REAL)
    date_envoi_devis: Mapped[Optional[int]] = mapped_column(Integer)
    timespan: Mapped[Optional[str]] = mapped_column(Text)
    lien_drive_client: Mapped[Optional[str]] = mapped_column(Text)
    lien_devis_zoho: Mapped[Optional[str]] = mapped_column(Text)
    url_spopo_hub: Mapped[Optional[str]] = mapped_column(Text)
    url_budget: Mapped[Optional[str]] = mapped_column(Text)
    url_projet_zoho: Mapped[Optional[str]] = mapped_column(Text)
    client_ids: Mapped[Optional[str]] = mapped_column(Text)
    parent_project_ids: Mapped[Optional[str]] = mapped_column(Text)
    sub_project_ids: Mapped[Optional[str]] = mapped_column(Text)
    contact_ids: Mapped[Optional[str]] = mapped_column(Text)
    lead_ids: Mapped[Optional[str]] = mapped_column(Text)
    note_ids: Mapped[Optional[str]] = mapped_column(Text)
    personne_ressource: Mapped[Optional[str]] = mapped_column(Text)
    abonnes: Mapped[Optional[str]] = mapped_column(Text)
    topo_actuel: Mapped[Optional[str]] = mapped_column(Text)
    autres_urls: Mapped[Optional[str]] = mapped_column(Text)
    collaborateurs_externes: Mapped[Optional[str]] = mapped_column(Text)
    statut_color: Mapped[Optional[str]] = mapped_column(Text)
    priorite_operationnelle_color: Mapped[Optional[str]] = mapped_column(Text)
    studio_type_color: Mapped[Optional[str]] = mapped_column(Text)
    studio_certitude_color: Mapped[Optional[str]] = mapped_column(Text)
    type_facturation_color: Mapped[Optional[str]] = mapped_column(Text)
    equipe_colors: Mapped[Optional[str]] = mapped_column(Text)
    types_activites_colors: Mapped[Optional[str]] = mapped_column(Text)
    date: Mapped[Optional[int]] = mapped_column(Integer)
    date_end: Mapped[Optional[int]] = mapped_column(Integer)
    personne_ressource_ids: Mapped[Optional[str]] = mapped_column(Text)
    abonnes_ids: Mapped[Optional[str]] = mapped_column(Text)
    planification_ids: Mapped[Optional[str]] = mapped_column(Text)
    evenements_lies_ids: Mapped[Optional[str]] = mapped_column(Text)

    project_activity_types: Mapped[list['ProjectActivityTypes']] = relationship('ProjectActivityTypes', back_populates='project')
    project_clients: Mapped[list['ProjectClients']] = relationship('ProjectClients', back_populates='project')
    project_contacts: Mapped[list['ProjectContacts']] = relationship('ProjectContacts', back_populates='project')
    project_events: Mapped[list['ProjectEvents']] = relationship('ProjectEvents', back_populates='project')
    project_hierarchy: Mapped[list['ProjectHierarchy']] = relationship('ProjectHierarchy', foreign_keys='[ProjectHierarchy.child_project_id]', back_populates='child_project')
    project_hierarchy_: Mapped[list['ProjectHierarchy']] = relationship('ProjectHierarchy', foreign_keys='[ProjectHierarchy.parent_project_id]', back_populates='parent_project')
    project_lead_sources: Mapped[list['ProjectLeadSources']] = relationship('ProjectLeadSources', back_populates='project')
    project_leads: Mapped[list['ProjectLeads']] = relationship('ProjectLeads', back_populates='project')
    project_notes: Mapped[list['ProjectNotes']] = relationship('ProjectNotes', back_populates='project')
    project_reservations: Mapped[list['ProjectReservations']] = relationship('ProjectReservations', back_populates='project')
    project_resource_persons: Mapped[list['ProjectResourcePersons']] = relationship('ProjectResourcePersons', back_populates='project')
    project_service_catalogue: Mapped[list['ProjectServiceCatalogue']] = relationship('ProjectServiceCatalogue', back_populates='project')
    project_subscribers: Mapped[list['ProjectSubscribers']] = relationship('ProjectSubscribers', back_populates='project')
    project_teams: Mapped[list['ProjectTeams']] = relationship('ProjectTeams', back_populates='project')
    task_projects: Mapped[list['TaskProjects']] = relationship('TaskProjects', back_populates='project')


# FTS5 virtual table - excluded from SQLAlchemy models
# t_projects_fts5 = Table(
#     'projects_fts5', Base.metadata,
#     Column('id', NullType),
#     Column('name', NullType),
#     Column('summary', NullType)
# )


# FTS5 internal tables - excluded from SQLAlchemy models
# class ProjectsFts5Config(Base):
#     __tablename__ = 'projects_fts5_config'
#     k: Mapped[Any] = mapped_column(NullType, primary_key=True)
#     v: Mapped[Optional[Any]] = mapped_column(NullType)
# 
# class ProjectsFts5Data(Base):
#     __tablename__ = 'projects_fts5_data'
#     id: Mapped[Optional[int]] = mapped_column(Integer, primary_key=True)
#     block: Mapped[Optional[bytes]] = mapped_column(LargeBinary)
# 
# class ProjectsFts5Docsize(Base):
#     __tablename__ = 'projects_fts5_docsize'
#     id: Mapped[Optional[int]] = mapped_column(Integer, primary_key=True)
#     sz: Mapped[Optional[bytes]] = mapped_column(LargeBinary)
# 
# class ProjectsFts5Idx(Base):
#     __tablename__ = 'projects_fts5_idx'
#     segid: Mapped[Any] = mapped_column(NullType, primary_key=True)
#     term: Mapped[Any] = mapped_column(NullType, primary_key=True)
#     pgno: Mapped[Optional[Any]] = mapped_column(NullType)


class Reservations(Base):
    __tablename__ = 'reservations'
    __table_args__ = (
        Index('reservations_notion_id_unique', 'notion_id', unique=True),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    created_time: Mapped[int] = mapped_column(Integer, nullable=False)
    last_edited_time: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    notion_id: Mapped[Optional[str]] = mapped_column(Text)
    notion_url: Mapped[Optional[str]] = mapped_column(Text)
    date: Mapped[Optional[int]] = mapped_column(Integer)
    date_end: Mapped[Optional[int]] = mapped_column(Integer)
    certitude: Mapped[Optional[str]] = mapped_column(Text)
    certitude_color: Mapped[Optional[str]] = mapped_column(Text)
    studio_affectation: Mapped[Optional[float]] = mapped_column(REAL)
    is_completed: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('false'))
    menage: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('false'))
    heures_planifiees: Mapped[Optional[float]] = mapped_column(REAL)
    heures_estimees: Mapped[Optional[float]] = mapped_column(REAL)
    pourcentage_heures: Mapped[Optional[float]] = mapped_column(REAL)
    asignee: Mapped[Optional[str]] = mapped_column(Text)

    project_reservations: Mapped[list['ProjectReservations']] = relationship('ProjectReservations', back_populates='reservation')
    reservation_assignees: Mapped[list['ReservationAssignees']] = relationship('ReservationAssignees', back_populates='reservation')
    reservation_resources: Mapped[list['ReservationResources']] = relationship('ReservationResources', back_populates='reservation')
    reservation_tasks: Mapped[list['ReservationTasks']] = relationship('ReservationTasks', back_populates='reservation')


class Resources(Base):
    __tablename__ = 'resources'
    __table_args__ = (
        Index('resources_notion_id_unique', 'notion_id', unique=True),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    created_time: Mapped[int] = mapped_column(Integer, nullable=False)
    last_edited_time: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    notion_id: Mapped[Optional[str]] = mapped_column(Text)
    notion_url: Mapped[Optional[str]] = mapped_column(Text)
    type: Mapped[Optional[str]] = mapped_column(Text)
    type_color: Mapped[Optional[str]] = mapped_column(Text)
    sous_type: Mapped[Optional[str]] = mapped_column(Text)
    sous_type_color: Mapped[Optional[str]] = mapped_column(Text)
    disponible_en_pret: Mapped[Optional[str]] = mapped_column(Text)
    disponible_en_pret_color: Mapped[Optional[str]] = mapped_column(Text)
    valeur: Mapped[Optional[float]] = mapped_column(REAL)
    date: Mapped[Optional[int]] = mapped_column(Integer)
    details: Mapped[Optional[str]] = mapped_column(Text)

    reservation_resources: Mapped[list['ReservationResources']] = relationship('ReservationResources', back_populates='resource')


class ServiceCatalogue(Base):
    __tablename__ = 'service_catalogue'

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[Optional[str]] = mapped_column(Text)
    description: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    project_service_catalogue: Mapped[list['ProjectServiceCatalogue']] = relationship('ProjectServiceCatalogue', back_populates='catalogue')


class Tasks(Base):
    __tablename__ = 'tasks'
    __table_args__ = (
        Index('tasks_notion_id_unique', 'notion_id', unique=True),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    created_time: Mapped[int] = mapped_column(Integer, nullable=False)
    last_edited_time: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    notion_id: Mapped[Optional[str]] = mapped_column(Text)
    notion_url: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[Optional[str]] = mapped_column(Text)
    status_color: Mapped[Optional[str]] = mapped_column(Text)
    priority: Mapped[Optional[str]] = mapped_column(Text)
    priority_color: Mapped[Optional[str]] = mapped_column(Text)
    date_prevue: Mapped[Optional[int]] = mapped_column(Integer)
    equipe: Mapped[Optional[str]] = mapped_column(Text)
    equipe_colors: Mapped[Optional[str]] = mapped_column(Text)
    url: Mapped[Optional[str]] = mapped_column(Text)
    assigne_par: Mapped[Optional[str]] = mapped_column(Text)

    reservation_tasks: Mapped[list['ReservationTasks']] = relationship('ReservationTasks', back_populates='task')
    task_contacts: Mapped[list['TaskContacts']] = relationship('TaskContacts', back_populates='task')
    task_hierarchy: Mapped[list['TaskHierarchy']] = relationship('TaskHierarchy', foreign_keys='[TaskHierarchy.child_task_id]', back_populates='child_task')
    task_hierarchy_: Mapped[list['TaskHierarchy']] = relationship('TaskHierarchy', foreign_keys='[TaskHierarchy.parent_task_id]', back_populates='parent_task')
    task_projects: Mapped[list['TaskProjects']] = relationship('TaskProjects', back_populates='task')
    task_responsibles: Mapped[list['TaskResponsibles']] = relationship('TaskResponsibles', back_populates='task')


class Teams(Base):
    __tablename__ = 'teams'
    __table_args__ = (
        Index('teams_name_unique', 'name', unique=True),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    color: Mapped[Optional[str]] = mapped_column(Text)
    description: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    project_teams: Mapped[list['ProjectTeams']] = relationship('ProjectTeams', back_populates='team')


class Threads(Base):
    __tablename__ = 'threads'
    __table_args__ = (
        Index('idx_threads_user_last_active', 'user_id', 'last_active_at'),
    )

    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[int] = mapped_column(Integer, nullable=False)
    last_active_at: Mapped[int] = mapped_column(Integer, nullable=False)
    thread_id: Mapped[Optional[str]] = mapped_column(Text, primary_key=True)
    title: Mapped[Optional[str]] = mapped_column(Text)
    total_tokens: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('0'))
    total_cost: Mapped[Optional[float]] = mapped_column(REAL, server_default=text('0.0'))
    metadata_: Mapped[Optional[str]] = mapped_column('metadata', Text)

    messages: Mapped[list['Messages']] = relationship('Messages', back_populates='thread')


class User(Base):
    __tablename__ = 'user'

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[Optional[str]] = mapped_column(Text)
    emailVerified: Mapped[Optional[int]] = mapped_column(Integer)
    image: Mapped[Optional[str]] = mapped_column(Text)
    notion_id: Mapped[Optional[str]] = mapped_column(Text)
    total_tokens: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('0'))
    total_price: Mapped[Optional[float]] = mapped_column(REAL, server_default=text('0'))
    last_token_update: Mapped[Optional[int]] = mapped_column(Integer)

    account: Mapped[list['Account']] = relationship('Account', back_populates='user')
    layout_templates: Mapped[list['LayoutTemplates']] = relationship('LayoutTemplates', back_populates='user')
    messages_legacy: Mapped[list['MessagesLegacy']] = relationship('MessagesLegacy', back_populates='user')
    project_resource_persons: Mapped[list['ProjectResourcePersons']] = relationship('ProjectResourcePersons', back_populates='user')
    project_subscribers: Mapped[list['ProjectSubscribers']] = relationship('ProjectSubscribers', back_populates='user')
    reservation_assignees: Mapped[list['ReservationAssignees']] = relationship('ReservationAssignees', back_populates='user')
    session: Mapped[list['Session']] = relationship('Session', back_populates='user')
    task_responsibles: Mapped[list['TaskResponsibles']] = relationship('TaskResponsibles', back_populates='user')
    user_messages: Mapped[list['UserMessages']] = relationship('UserMessages', foreign_keys='[UserMessages.receiver_id]', back_populates='receiver')
    user_messages_: Mapped[list['UserMessages']] = relationship('UserMessages', foreign_keys='[UserMessages.sender_id]', back_populates='sender')
    view_states: Mapped[list['ViewStates']] = relationship('ViewStates', back_populates='user')


class Account(Base):
    __tablename__ = 'account'

    userId: Mapped[str] = mapped_column(ForeignKey('user.id'), nullable=False)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, primary_key=True)
    providerAccountId: Mapped[str] = mapped_column(Text, primary_key=True)
    refresh_token: Mapped[Optional[str]] = mapped_column(Text)
    access_token: Mapped[Optional[str]] = mapped_column(Text)
    expires_at: Mapped[Optional[int]] = mapped_column(Integer)
    token_type: Mapped[Optional[str]] = mapped_column(Text)
    scope: Mapped[Optional[str]] = mapped_column(Text)
    id_token: Mapped[Optional[str]] = mapped_column(Text)
    session_state: Mapped[Optional[str]] = mapped_column(Text)

    user: Mapped['User'] = relationship('User', back_populates='account')


class ContactLeadSources(Base):
    __tablename__ = 'contact_lead_sources'

    contact_id: Mapped[str] = mapped_column(ForeignKey('contacts.notion_id'), primary_key=True)
    lead_source_id: Mapped[str] = mapped_column(ForeignKey('lead_sources.id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    contact: Mapped['Contacts'] = relationship('Contacts', back_populates='contact_lead_sources')
    lead_source: Mapped['LeadSources'] = relationship('LeadSources', back_populates='contact_lead_sources')


class LayoutTemplates(Base):
    __tablename__ = 'layout_templates'

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('user.id'), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    root_node: Mapped[str] = mapped_column(Text, nullable=False)
    window_definitions: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    user: Mapped['User'] = relationship('User', back_populates='layout_templates')


class Messages(Base):
    __tablename__ = 'messages'
    __table_args__ = (
        UniqueConstraint('thread_id', 'msg_order'),
        Index('idx_messages_thread_id', 'thread_id'),
        Index('idx_messages_thread_order', 'thread_id', 'msg_order')
    )

    thread_id: Mapped[str] = mapped_column(ForeignKey('threads.thread_id', ondelete='CASCADE'), nullable=False)
    role: Mapped[str] = mapped_column(Enum('user', 'assistant', 'system', 'tool'), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    msg_order: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[int] = mapped_column(Integer, nullable=False)
    message_id: Mapped[Optional[str]] = mapped_column(Text, primary_key=True)
    metadata_: Mapped[Optional[str]] = mapped_column('metadata', Text)

    thread: Mapped['Threads'] = relationship('Threads', back_populates='messages')


class MessagesLegacy(Base):
    __tablename__ = 'messages_legacy'

    thread_id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[Optional[str]] = mapped_column(ForeignKey('user.id'))
    user_message: Mapped[Optional[str]] = mapped_column(Text)
    llm_reply: Mapped[Optional[str]] = mapped_column(Text)
    sql_query: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[Optional[int]] = mapped_column(Integer)
    updated_at: Mapped[Optional[int]] = mapped_column(Integer)
    prompt_tokens: Mapped[Optional[int]] = mapped_column(Integer)
    completion_tokens: Mapped[Optional[int]] = mapped_column(Integer)
    total_tokens: Mapped[Optional[int]] = mapped_column(Integer)
    price: Mapped[Optional[float]] = mapped_column(REAL)
    model_used: Mapped[Optional[str]] = mapped_column(Text)
    render_type: Mapped[Optional[str]] = mapped_column(Text)
    query_result: Mapped[Optional[str]] = mapped_column(Text)

    user: Mapped[Optional['User']] = relationship('User', back_populates='messages_legacy')


class ProjectActivityTypes(Base):
    __tablename__ = 'project_activity_types'

    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id'), primary_key=True)
    activity_type_id: Mapped[str] = mapped_column(ForeignKey('activity_types.id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    activity_type: Mapped['ActivityTypes'] = relationship('ActivityTypes', back_populates='project_activity_types')
    project: Mapped['Projects'] = relationship('Projects', back_populates='project_activity_types')


class ProjectClients(Base):
    __tablename__ = 'project_clients'

    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id'), primary_key=True)
    contact_id: Mapped[str] = mapped_column(ForeignKey('contacts.notion_id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    contact: Mapped['Contacts'] = relationship('Contacts', back_populates='project_clients')
    project: Mapped['Projects'] = relationship('Projects', back_populates='project_clients')


class ProjectContacts(Base):
    __tablename__ = 'project_contacts'

    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id'), primary_key=True)
    contact_id: Mapped[str] = mapped_column(ForeignKey('contacts.notion_id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    contact: Mapped['Contacts'] = relationship('Contacts', back_populates='project_contacts')
    project: Mapped['Projects'] = relationship('Projects', back_populates='project_contacts')


class ProjectEvents(Base):
    __tablename__ = 'project_events'

    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id'), primary_key=True)
    event_id: Mapped[str] = mapped_column(ForeignKey('events.id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    event: Mapped['Events'] = relationship('Events', back_populates='project_events')
    project: Mapped['Projects'] = relationship('Projects', back_populates='project_events')


class ProjectHierarchy(Base):
    __tablename__ = 'project_hierarchy'

    parent_project_id: Mapped[str] = mapped_column(ForeignKey('projects.id'), primary_key=True)
    child_project_id: Mapped[str] = mapped_column(ForeignKey('projects.id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    child_project: Mapped['Projects'] = relationship('Projects', foreign_keys=[child_project_id], back_populates='project_hierarchy')
    parent_project: Mapped['Projects'] = relationship('Projects', foreign_keys=[parent_project_id], back_populates='project_hierarchy_')


class ProjectLeadSources(Base):
    __tablename__ = 'project_lead_sources'

    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id'), primary_key=True)
    lead_source_id: Mapped[str] = mapped_column(ForeignKey('lead_sources.id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    lead_source: Mapped['LeadSources'] = relationship('LeadSources', back_populates='project_lead_sources')
    project: Mapped['Projects'] = relationship('Projects', back_populates='project_lead_sources')


class ProjectLeads(Base):
    __tablename__ = 'project_leads'

    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id'), primary_key=True)
    contact_id: Mapped[str] = mapped_column(ForeignKey('contacts.notion_id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    contact: Mapped['Contacts'] = relationship('Contacts', back_populates='project_leads')
    project: Mapped['Projects'] = relationship('Projects', back_populates='project_leads')


class ProjectNotes(Base):
    __tablename__ = 'project_notes'

    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id'), primary_key=True)
    note_id: Mapped[str] = mapped_column(ForeignKey('notes.notion_id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    note: Mapped['Notes'] = relationship('Notes', back_populates='project_notes')
    project: Mapped['Projects'] = relationship('Projects', back_populates='project_notes')


class ProjectReservations(Base):
    __tablename__ = 'project_reservations'

    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id'), primary_key=True)
    reservation_id: Mapped[str] = mapped_column(ForeignKey('reservations.id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    project: Mapped['Projects'] = relationship('Projects', back_populates='project_reservations')
    reservation: Mapped['Reservations'] = relationship('Reservations', back_populates='project_reservations')


class ProjectResourcePersons(Base):
    __tablename__ = 'project_resource_persons'

    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id'), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('user.id'), primary_key=True)
    notion_person_id: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    project: Mapped['Projects'] = relationship('Projects', back_populates='project_resource_persons')
    user: Mapped['User'] = relationship('User', back_populates='project_resource_persons')


class ProjectServiceCatalogue(Base):
    __tablename__ = 'project_service_catalogue'

    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id'), primary_key=True)
    catalogue_id: Mapped[str] = mapped_column(ForeignKey('service_catalogue.id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    catalogue: Mapped['ServiceCatalogue'] = relationship('ServiceCatalogue', back_populates='project_service_catalogue')
    project: Mapped['Projects'] = relationship('Projects', back_populates='project_service_catalogue')


class ProjectSubscribers(Base):
    __tablename__ = 'project_subscribers'

    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id'), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('user.id'), primary_key=True)
    notion_person_id: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    project: Mapped['Projects'] = relationship('Projects', back_populates='project_subscribers')
    user: Mapped['User'] = relationship('User', back_populates='project_subscribers')


class ProjectTeams(Base):
    __tablename__ = 'project_teams'

    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id'), primary_key=True)
    team_id: Mapped[str] = mapped_column(ForeignKey('teams.id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    project: Mapped['Projects'] = relationship('Projects', back_populates='project_teams')
    team: Mapped['Teams'] = relationship('Teams', back_populates='project_teams')


class ReservationAssignees(Base):
    __tablename__ = 'reservation_assignees'

    reservation_id: Mapped[str] = mapped_column(ForeignKey('reservations.id'), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('user.id'), primary_key=True)
    notion_person_id: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    reservation: Mapped['Reservations'] = relationship('Reservations', back_populates='reservation_assignees')
    user: Mapped['User'] = relationship('User', back_populates='reservation_assignees')


class ReservationResources(Base):
    __tablename__ = 'reservation_resources'

    reservation_id: Mapped[str] = mapped_column(ForeignKey('reservations.id'), primary_key=True)
    resource_id: Mapped[str] = mapped_column(ForeignKey('resources.id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    reservation: Mapped['Reservations'] = relationship('Reservations', back_populates='reservation_resources')
    resource: Mapped['Resources'] = relationship('Resources', back_populates='reservation_resources')


class ReservationTasks(Base):
    __tablename__ = 'reservation_tasks'

    reservation_id: Mapped[str] = mapped_column(ForeignKey('reservations.id'), primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey('tasks.id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    reservation: Mapped['Reservations'] = relationship('Reservations', back_populates='reservation_tasks')
    task: Mapped['Tasks'] = relationship('Tasks', back_populates='reservation_tasks')


class Session(Base):
    __tablename__ = 'session'

    sessionToken: Mapped[str] = mapped_column(Text, primary_key=True)
    userId: Mapped[str] = mapped_column(ForeignKey('user.id'), nullable=False)
    expires: Mapped[int] = mapped_column(Integer, nullable=False)

    user: Mapped['User'] = relationship('User', back_populates='session')


class TaskContacts(Base):
    __tablename__ = 'task_contacts'

    task_id: Mapped[str] = mapped_column(ForeignKey('tasks.id'), primary_key=True)
    contact_id: Mapped[str] = mapped_column(ForeignKey('contacts.notion_id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    contact: Mapped['Contacts'] = relationship('Contacts', back_populates='task_contacts')
    task: Mapped['Tasks'] = relationship('Tasks', back_populates='task_contacts')


class TaskHierarchy(Base):
    __tablename__ = 'task_hierarchy'

    parent_task_id: Mapped[str] = mapped_column(ForeignKey('tasks.id'), primary_key=True)
    child_task_id: Mapped[str] = mapped_column(ForeignKey('tasks.id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    child_task: Mapped['Tasks'] = relationship('Tasks', foreign_keys=[child_task_id], back_populates='task_hierarchy')
    parent_task: Mapped['Tasks'] = relationship('Tasks', foreign_keys=[parent_task_id], back_populates='task_hierarchy_')


class TaskProjects(Base):
    __tablename__ = 'task_projects'

    task_id: Mapped[str] = mapped_column(ForeignKey('tasks.id'), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id'), primary_key=True)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    project: Mapped['Projects'] = relationship('Projects', back_populates='task_projects')
    task: Mapped['Tasks'] = relationship('Tasks', back_populates='task_projects')


class TaskResponsibles(Base):
    __tablename__ = 'task_responsibles'

    task_id: Mapped[str] = mapped_column(ForeignKey('tasks.id'), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('user.id'), primary_key=True)
    notion_person_id: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    task: Mapped['Tasks'] = relationship('Tasks', back_populates='task_responsibles')
    user: Mapped['User'] = relationship('User', back_populates='task_responsibles')


class UserMessages(Base):
    __tablename__ = 'user_messages'

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    sender_id: Mapped[str] = mapped_column(ForeignKey('user.id'), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    receiver_id: Mapped[Optional[str]] = mapped_column(ForeignKey('user.id'))
    conversation_id: Mapped[Optional[str]] = mapped_column(Text)
    read: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('false'))
    read_at: Mapped[Optional[int]] = mapped_column(Integer)
    created_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('\'"2025-12-02T02:44:42.586Z"\''))
    updated_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('\'"2025-12-02T02:44:42.586Z"\''))
    deleted_at: Mapped[Optional[int]] = mapped_column(Integer)

    receiver: Mapped[Optional['User']] = relationship('User', foreign_keys=[receiver_id], back_populates='user_messages')
    sender: Mapped['User'] = relationship('User', foreign_keys=[sender_id], back_populates='user_messages_')


class ViewStates(Base):
    __tablename__ = 'view_states'

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('user.id'), nullable=False)
    workspace_order: Mapped[str] = mapped_column(Text, nullable=False)
    floating_order: Mapped[str] = mapped_column(Text, nullable=False)
    active_workspace_id: Mapped[Optional[str]] = mapped_column(Text)
    selections: Mapped[Optional[str]] = mapped_column(Text, server_default=text("'{}'"))
    updated_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    user: Mapped['User'] = relationship('User', back_populates='view_states')
    windows: Mapped[list['Windows']] = relationship('Windows', back_populates='view_state')
    workspaces: Mapped[list['Workspaces']] = relationship('Workspaces', back_populates='view_state')


class Windows(Base):
    __tablename__ = 'windows'

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[str] = mapped_column(Text, nullable=False)
    view_state_id: Mapped[Optional[str]] = mapped_column(ForeignKey('view_states.id'))
    view_config: Mapped[Optional[str]] = mapped_column(Text)
    updated_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    view_state: Mapped[Optional['ViewStates']] = relationship('ViewStates', back_populates='windows')


class Workspaces(Base):
    __tablename__ = 'workspaces'

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    is_locked: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text('false'))
    root_node: Mapped[str] = mapped_column(Text, nullable=False)
    view_state_id: Mapped[Optional[str]] = mapped_column(ForeignKey('view_states.id'))
    updated_at: Mapped[Optional[int]] = mapped_column(Integer, server_default=text('unixepoch()'))

    view_state: Mapped[Optional['ViewStates']] = relationship('ViewStates', back_populates='workspaces')

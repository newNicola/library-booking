import request from './request'

export const login = (username, password) =>
  request.post('/auth/login', { username, password })

export const getMe = () => request.get('/auth/me')

export const getKey = () => request.get('/key')

export const updateKey = (key) => request.put('/key', { key })

export const getVersion = () => request.get('/version')

export const updateVersion = (minClientVersion) => request.put('/version', { min_client_version: minClientVersion })

export const getLogs = (params) => request.get('/logs', { params })

export const getActivities = (params) => request.get('/admin/activities', { params })

export const getBans = (params) => request.get('/bans', { params })

export const addBan = (data) => request.post('/bans', data)

export const updateBan = (id, data) => request.put(`/bans/${id}`, data)

export const deleteBan = (id) => request.delete(`/bans/${id}`)

export const getAnnouncements = (params) => request.get('/announcements', { params })

export const addAnnouncement = (data) => request.post('/announcements', data)

export const updateAnnouncement = (id, data) => request.put(`/announcements/${id}`, data)

export const deleteAnnouncement = (id) => request.delete(`/announcements/${id}`)

export const getStats = () => request.get('/stats')
